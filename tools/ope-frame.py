#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Raw frames through the camera's offline ISP (OPE), on the device.

  ope-frame.py (--raw <file> | --camera 0|1) [--size WxH] [--out <file.png>] [--nv12 <file>] [options]
  ope-frame.py --stream <frames> --camera 0|1|both [--size WxH] [--out <file.png>] [--nv12 <file>|-] [options]

The raw frame is 2592x1944 packed SGRBG10 (3240 bytes per line), from a file or from a front camera. The
parameters are fixed: black level 64, grey-world white balance computed here from the frame, an identity
colour matrix and the sRGB curve; the driver's defaults do the demosaic and RGB to YUV. --size scales the
output down in the OPE (648x486 is a quarter). --cpu makes the picture without the OPE, by averaging
2x2 blocks, as the reference for what the OPE's should look like; it runs on any machine.

--stream sends every frame of one or both cameras through the OPE without copying it, sets exposure, gain and
white balance from the raw frames (auto_adjust), and prints the frame rate, the camera frames that were lost
and the time per frame. --out gets the last frame (of each camera, with -cam0 and -cam1 in the name); --nv12
gets every frame, and "--nv12 -" writes them to the standard output for a live picture on another machine:

  ssh <device> python3 ope-frame.py --stream 900 --camera 0 --size 648x486 --nv12 - |
    ffplay -f rawvideo -pixel_format nv12 -video_size 648x486 -framerate 30 -

The OPE has to be probed first (lts/README.md, Camera). Needs python3-numpy, and media-ctl for
--camera; nothing else may hold the cameras open.
"""
import argparse
import collections
import ctypes as C
import fcntl
import glob
import mmap
import os
import select
import struct
import subprocess
import sys
import time
import zlib

try:
    import numpy as np
except ImportError:
    np = None                            # the parameter blocks and V4L2 structures work without it

WIDTH, HEIGHT, STRIDE = 2592, 1944, 3240
BLACK = 64                               # of 1023, both sensors
TIMEOUT = 2.0                            # seconds for one frame


# --- parameter blocks (include/uapi/linux/media/qcom/camss-config.h, linux/media/v4l2-isp.h)
class BlockHeader(C.Structure):
    _fields_ = [('type', C.c_uint16), ('flags', C.c_uint16), ('size', C.c_uint32)]


class WbGain(C.Structure):
    _fields_ = [('header', BlockHeader)] + [(n, C.c_uint16) for n in (
        'g_gain', 'b_gain', 'r_gain', 'g_sub', 'b_sub', 'r_sub', 'g_add', 'b_add', 'r_add')] + [
        ('_pad', C.c_uint16 * 3)]


class ColorCorrect(C.Structure):
    _fields_ = [('header', BlockHeader)] + [(n, C.c_int16 * 3) for n in 'abck'] + [
        ('qfactor', C.c_uint16), ('_pad', C.c_uint16 * 3)]


class Gamma(C.Structure):
    _fields_ = [('header', BlockHeader)] + [(n, C.c_uint16 * 256) for n in ('glut', 'blut', 'rlut')]


BLOCK_TYPE = {WbGain: 1, ColorCorrect: 3, Gamma: 4}
BLOCK_ENABLE = 1 << 1
PARAMS_VERSION = 1


def q10(gain):
    """A 15-bit gain with 10 fractional bits."""
    return min(max(round(gain * 1024), 0), 0x7fff)


def wb_block(r, g, b, black=BLACK):
    """Gains after the black level, which is subtracted at 16-bit full scale."""
    sub = round(black * 65535 / 1023)
    return WbGain(r_gain=q10(r), g_gain=q10(g), b_gain=q10(b), r_sub=sub, g_sub=sub, b_sub=sub)


def ccm_block(m=((1, 0, 0), (0, 1, 0), (0, 0, 1))):
    """m: rows R, G, B of the output over R, G, B of the input. The hardware's order is G, B, R."""
    rows = [m[i] for i in (1, 2, 0)]
    fix = [[round(v * 256) for v in row] for row in rows]                       # qfactor 1: 12-bit, Q8
    if any(not -2048 <= v <= 2047 for row in fix for v in row):
        raise ValueError('colour matrix coefficient outside -8 .. 7.996')
    vec = C.c_int16 * 3
    return ColorCorrect(a=vec(*(r[1] for r in fix)), b=vec(*(r[2] for r in fix)), c=vec(*(r[0] for r in fix)),
                        qfactor=1)


def srgb(x):
    """The sRGB curve of one value in 0 .. 1."""
    return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def gamma_block():
    lut = (C.c_uint16 * 256)(*(round(srgb(i / 255) * 255) for i in range(256)))
    return Gamma(glut=lut, blut=lut, rlut=lut)


def params_buffer(blocks):
    """struct v4l2_isp_buffer with the blocks one after the other."""
    data = b''
    for b in blocks:
        b.header = BlockHeader(BLOCK_TYPE[type(b)], BLOCK_ENABLE, C.sizeof(b))
        data += bytes(b)
    return struct.pack('<II', PARAMS_VERSION, len(data)) + data


# --- pictures
def unpack10(raw):
    """Packed 10-bit rows (four high bytes, then the four low bit pairs) as a uint16 array."""
    p = np.frombuffer(raw, np.uint8).reshape(HEIGHT, STRIDE)[:, :WIDTH * 5 // 4].reshape(HEIGHT, -1, 5)
    low = (p[:, :, 4:5] >> np.array([0, 2, 4, 6], np.uint8)) & 3
    return ((p[:, :, :4].astype(np.uint16) << 2) | low).reshape(HEIGHT, WIDTH)


def bayer_blocks(px):
    """The g1, r, b, g2 pixels of the 2x2 blocks (GR/BG)."""
    return [px[y::2, x::2] for y, x in ((0, 0), (0, 1), (1, 0), (1, 1))]


def sample_blocks(raw, step=16):
    """bayer_blocks() of every step-th block line, and there of the first two pixels of every step-th group of
    four: about 10000 blocks, read straight from the packed frame."""
    p = np.frombuffer(raw, np.uint8, STRIDE * HEIGHT).reshape(HEIGHT, STRIDE)
    out = []
    for y in (0, 1):
        g = p[y::2 * step].reshape(-1, STRIDE // 5, 5)[:, ::step].astype(np.uint16)
        out += [g[:, :, 0] << 2 | g[:, :, 4] & 3, g[:, :, 1] << 2 | g[:, :, 4] >> 2 & 3]
    return out


def grey_world(blocks, black=BLACK):
    """(r, g, b) gains: equal channel means over the blocks with no clipped pixel, and full scale restored
    after the black level."""
    g1, r, b, g2 = (c.astype(np.float64) - black for c in blocks)
    ok = np.maximum.reduce([g1, r, b, g2]) < 1000 - black
    if not ok.any():
        raise ValueError('every pixel block is clipped')
    mr, mb = r[ok].mean(), b[ok].mean()
    mg = (g1[ok].mean() + g2[ok].mean()) / 2
    if min(mr, mg, mb) <= 0:
        raise ValueError('the frame is black')
    full = 1023 / (1023 - black)
    return full * mg / mr, full, full * mg / mb


def cpu_picture(px, gains, black=BLACK):
    """Half-size RGB with the OPE's steps: black level, gains, sRGB curve."""
    f = np.clip(px.astype(np.float64) - black, 0, None) / 1023
    rgb = np.stack([f[0::2, 1::2], (f[0::2, 0::2] + f[1::2, 1::2]) / 2, f[1::2, 0::2]], axis=-1)
    curve = np.array([round(srgb(i / 4095) * 255) for i in range(4096)], np.uint8)
    return curve[np.rint(np.clip(rgb * np.array(gains), 0, 1) * 4095).astype(np.uint16)]


def nv12_rows(data, stride, w, h):
    """The Y and CbCr planes without the padding at the end of the lines."""
    a = np.frombuffer(data, np.uint8, stride * h * 3 // 2).reshape(h * 3 // 2, stride)[:, :w]
    return a[:h], a[h:].reshape(h // 2, w // 2, 2)


def nv12_rgb(y, c):
    """BT.601 full range, the driver's default matrix."""
    y = y.astype(np.float32)
    cb, cr = (np.repeat(np.repeat(c[:, :, i].astype(np.float32) - 128, 2, 0), 2, 1) for i in (0, 1))
    rgb = np.stack([y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb], axis=-1)
    return np.rint(np.clip(rgb, 0, 255)).astype(np.uint8)


def write_png(path, rgb):
    h, w, _ = rgb.shape
    rows = np.zeros((h, 1 + w * 3), np.uint8)
    rows[:, 1:] = rgb.reshape(h, -1)

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) +
                chunk(b'IDAT', zlib.compress(rows.tobytes(), 3)) + chunk(b'IEND', b''))


# --- automatic exposure and white balance
Sensor = collections.namedtuple('Sensor', 'exposure gain max_exposure min_gain max_gain')     # lines, 1024 = 1x
TARGET = 0.18                            # mean luma of the white-balanced frame, linear, of full scale
NEUTRAL = (1023 / (1023 - BLACK),) * 3


def auto_adjust(blocks, sensor):
    """((r, g, b) gains, exposure, analogue gain) for the next frames, from the blocks of one raw frame.

    Grey-world white balance; one step of at most a factor of two towards the target luma, with the exposure
    time used up before the gain. The frame rate stays: the exposure ends at the sensor's current limit."""
    try:
        gains = grey_world(blocks)
    except ValueError:                   # black or clipped all over
        gains = NEUTRAL
    g1, r, b, g2 = (np.clip(c.astype(np.float64) - BLACK, 0, None).mean() / 1023 for c in blocks)
    luma = 0.299 * r * gains[0] + 0.587 * (g1 + g2) / 2 * gains[1] + 0.114 * b * gains[2]
    factor = min(max(TARGET / max(luma, 1e-6), 0.5), 2)
    if 0.9 < factor < 1.1:
        return gains, sensor.exposure, sensor.gain
    total = sensor.exposure * sensor.gain * factor
    exposure = min(max(round(total / sensor.min_gain), 4), sensor.max_exposure)
    return gains, exposure, min(max(round(total / exposure), sensor.min_gain), sensor.max_gain)


# --- V4L2 (linux/videodev2.h, linux/v4l2-subdev.h, 64-bit)
class PlaneFmt(C.Structure):
    _fields_ = [('sizeimage', C.c_uint32), ('bytesperline', C.c_uint32), ('reserved', C.c_uint16 * 6)]


class PixMp(C.Structure):
    _fields_ = [('width', C.c_uint32), ('height', C.c_uint32), ('pixelformat', C.c_uint32),
                ('field', C.c_uint32), ('colorspace', C.c_uint32), ('plane_fmt', PlaneFmt * 8),
                ('num_planes', C.c_uint8), ('flags', C.c_uint8), ('ycbcr_enc', C.c_uint8),
                ('quantization', C.c_uint8), ('xfer_func', C.c_uint8), ('reserved', C.c_uint8 * 7)]


class FmtUnion(C.Union):
    _fields_ = [('pix_mp', PixMp), ('raw', C.c_uint8 * 200), ('align', C.c_uint64)]


class Format(C.Structure):
    _fields_ = [('type', C.c_uint32), ('fmt', FmtUnion)]


class RequestBuffers(C.Structure):
    _fields_ = [('count', C.c_uint32), ('type', C.c_uint32), ('memory', C.c_uint32),
                ('capabilities', C.c_uint32), ('flags', C.c_uint8), ('reserved', C.c_uint8 * 3)]


class PlaneMem(C.Union):
    _fields_ = [('mem_offset', C.c_uint32), ('userptr', C.c_uint64), ('fd', C.c_int32)]


class Plane(C.Structure):
    _fields_ = [('bytesused', C.c_uint32), ('length', C.c_uint32), ('m', PlaneMem),
                ('data_offset', C.c_uint32), ('reserved', C.c_uint32 * 11)]


class BufMem(C.Union):
    _fields_ = [('offset', C.c_uint32), ('userptr', C.c_uint64), ('planes', C.POINTER(Plane)), ('fd', C.c_int32)]


class Buffer(C.Structure):
    _fields_ = [('index', C.c_uint32), ('type', C.c_uint32), ('bytesused', C.c_uint32), ('flags', C.c_uint32),
                ('field', C.c_uint32), ('timestamp', C.c_int64 * 2), ('timecode', C.c_uint8 * 16),
                ('sequence', C.c_uint32), ('memory', C.c_uint32), ('m', BufMem), ('length', C.c_uint32),
                ('reserved2', C.c_uint32), ('request_fd', C.c_int32)]


class StreamParm(C.Structure):
    _fields_ = [('type', C.c_uint32), ('capability', C.c_uint32), ('outputmode', C.c_uint32),
                ('numerator', C.c_uint32), ('denominator', C.c_uint32), ('raw', C.c_uint8 * 184)]


class MbusFmt(C.Structure):
    _fields_ = [('width', C.c_uint32), ('height', C.c_uint32), ('code', C.c_uint32), ('field', C.c_uint32),
                ('colorspace', C.c_uint32), ('reserved', C.c_uint16 * 14)]


class SubdevFormat(C.Structure):
    _fields_ = [('which', C.c_uint32), ('pad', C.c_uint32), ('format', MbusFmt), ('stream', C.c_uint32),
                ('reserved', C.c_uint32 * 7)]


class Rect(C.Structure):
    _fields_ = [('left', C.c_int32), ('top', C.c_int32), ('width', C.c_uint32), ('height', C.c_uint32)]


class SubdevSelection(C.Structure):
    _fields_ = [('which', C.c_uint32), ('pad', C.c_uint32), ('target', C.c_uint32), ('flags', C.c_uint32),
                ('r', Rect), ('stream', C.c_uint32), ('reserved', C.c_uint32 * 7)]


class ExportBuffer(C.Structure):
    _fields_ = [('type', C.c_uint32), ('index', C.c_uint32), ('plane', C.c_uint32), ('flags', C.c_uint32),
                ('fd', C.c_int32), ('reserved', C.c_uint32 * 11)]


class Control(C.Structure):
    _fields_ = [('id', C.c_uint32), ('value', C.c_int32)]


class QueryCtrl(C.Structure):
    _fields_ = [('id', C.c_uint32), ('type', C.c_uint32), ('name', C.c_uint8 * 32), ('minimum', C.c_int32),
                ('maximum', C.c_int32), ('step', C.c_int32), ('default_value', C.c_int32),
                ('flags', C.c_uint32), ('reserved', C.c_uint32 * 2)]


def _ioc(direction, nr, ctype):
    return direction << 30 | C.sizeof(ctype) << 16 | ord('V') << 8 | nr


S_FMT, REQBUFS = _ioc(3, 5, Format), _ioc(3, 8, RequestBuffers)
QUERYBUF, QBUF, DQBUF = _ioc(3, 9, Buffer), _ioc(3, 15, Buffer), _ioc(3, 17, Buffer)
STREAMON, STREAMOFF = _ioc(1, 18, C.c_int), _ioc(1, 19, C.c_int)
S_PARM, EXPBUF = _ioc(3, 22, StreamParm), _ioc(3, 16, ExportBuffer)
G_CTRL, S_CTRL, QUERYCTRL = _ioc(3, 27, Control), _ioc(3, 28, Control), _ioc(3, 36, QueryCtrl)
SUBDEV_S_FMT, SUBDEV_S_SELECTION = _ioc(3, 5, SubdevFormat), _ioc(3, 62, SubdevSelection)

VIDEO_CAPTURE_MPLANE, VIDEO_OUTPUT_MPLANE, META_OUTPUT = 9, 10, 14
MEMORY_MMAP, MEMORY_DMABUF, FIELD_NONE, SUBDEV_ACTIVE = 1, 4, 1, 1
CID_EXPOSURE, CID_ANALOGUE_GAIN = 0x00980911, 0x009e0903
BUF_FLAG_ERROR = 0x40
SEL_CROP, SEL_COMPOSE = 0x0000, 0x0100
SGRBG10_1X10, YUYV8_1_5X8 = 0x300a, 0x2004
FMT_SGRBG10P = int.from_bytes(b'pgAA', 'little')
FMT_NV12 = int.from_bytes(b'NV12', 'little')


def close_all(calls):
    """Makes every (function, arguments...) call in order, also after one that raises; raises at the end."""
    if calls:
        try:
            calls[0][0](*calls[0][1:])
        finally:
            close_all(calls[1:])


Done = collections.namedtuple('Done', 'index error sequence time')      # time: the buffer's timestamp, s


class Queue:
    """A video node with single-plane buffers: its own, memory-mapped, or another node's (DMABUF)."""

    def __init__(self, path, buftype):
        self.path, self.type, self.maps, self.on, self.memory = path, buftype, [], False, MEMORY_MMAP
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    def ioctl(self, request, arg):
        try:
            fcntl.ioctl(self.fd, request, arg)
        except OSError as e:
            raise OSError(e.errno, f'{self.path}: ioctl {request & 0xff}: {e.strerror}') from None
        return arg

    def set_format(self, w, h, fourcc):
        f = Format(type=self.type)
        f.fmt.pix_mp = PixMp(width=w, height=h, pixelformat=fourcc, field=FIELD_NONE, num_planes=1)
        p = self.ioctl(S_FMT, f).fmt.pix_mp
        if (p.width, p.height, p.pixelformat) != (w, h, fourcc):
            raise ValueError(f'{self.path}: got {p.width}x{p.height} {p.pixelformat:#x} for {w}x{h} {fourcc:#x}')
        return p.plane_fmt[0].bytesperline

    def buffer(self, index=0):
        b = Buffer(index=index, type=self.type, memory=self.memory)
        plane = Plane()
        if self.type != META_OUTPUT:
            b.m.planes, b.length = C.pointer(plane), 1
        return b, plane

    def allocate(self, count, memory=MEMORY_MMAP):
        """The number of buffers, which the driver may raise."""
        self.memory = memory
        n = self.ioctl(REQBUFS, RequestBuffers(count=count, type=self.type, memory=memory)).count
        if n < count:
            raise OSError(f'{self.path}: {n} buffers instead of {count}')
        for i in range(n if memory == MEMORY_MMAP else 0):
            b, plane = self.buffer(i)
            self.ioctl(QUERYBUF, b)
            length, offset = (b.length, b.m.offset) if self.type == META_OUTPUT else (plane.length, plane.m.mem_offset)
            self.maps.append(mmap.mmap(self.fd, length, offset=offset))
        return n

    def export(self, index):
        """A DMABUF file descriptor of a buffer; the caller closes it."""
        return self.ioctl(EXPBUF, ExportBuffer(type=self.type, index=index, flags=os.O_CLOEXEC)).fd

    def queue(self, index=0, data=None, dmabuf=None, used=0):
        """data: bytes to copy into the buffer; dmabuf: the buffer itself, with `used` bytes in it."""
        b, plane = self.buffer(index)
        if data is not None:
            if len(data) > len(self.maps[index]):
                raise ValueError(f'{self.path}: {len(data)} bytes for a buffer of {len(self.maps[index])}')
            self.maps[index][:len(data)] = data
            b.bytesused = plane.bytesused = len(data)
        if dmabuf is not None:
            plane.m.fd, plane.bytesused, plane.length = dmabuf, used, used
        self.ioctl(QBUF, b)

    def dequeue(self, timeout=TIMEOUT):
        p = select.poll()
        p.register(self.fd, self.ready_event())
        if not p.poll(timeout * 1000):
            raise TimeoutError(f'{self.path}: no buffer after {timeout} s')
        b, plane = self.buffer()
        self.ioctl(DQBUF, b)
        return Done(b.index, bool(b.flags & BUF_FLAG_ERROR), b.sequence, b.timestamp[0] + b.timestamp[1] / 1e6)

    def ready_event(self):
        return select.POLLOUT if self.type in (VIDEO_OUTPUT_MPLANE, META_OUTPUT) else select.POLLIN

    def stream(self, on):
        self.ioctl(STREAMON if on else STREAMOFF, C.c_int(self.type))
        self.on = on

    def close(self):
        try:
            if self.on:
                self.stream(False)
        finally:
            for m in self.maps:
                try:
                    m.close()
                except BufferError:      # an array of an interrupted call still points into it
                    pass
            os.close(self.fd)


def nodes():
    """{entity name: device node} of the V4L2 devices."""
    names = {}
    for p in glob.glob('/sys/class/video4linux/*/name'):
        with open(p) as f:
            names[f.read().strip()] = '/dev/' + p.split('/')[-2]
    return names


def subdev(path, request, arg):
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.ioctl(fd, request, arg)
    finally:
        os.close(fd)
    return arg


def set_pad(path, pad, w, h, code):
    f = subdev(path, SUBDEV_S_FMT, SubdevFormat(which=SUBDEV_ACTIVE, pad=pad, format=MbusFmt(
        width=w, height=h, code=code, field=FIELD_NONE))).format
    if (f.width, f.height, f.code) != (w, h, code):
        raise ValueError(f'{path} pad {pad}: got {f.width}x{f.height} {f.code:#x} for {w}x{h} {code:#x}')


def set_rect(path, pad, target, w, h):
    r = subdev(path, SUBDEV_S_SELECTION, SubdevSelection(which=SUBDEV_ACTIVE, pad=pad, target=target,
                                                         r=Rect(0, 0, w, h))).r
    if (r.left, r.top, r.width, r.height) != (0, 0, w, h):
        raise ValueError(f'{path} pad {pad}: got {r.width}x{r.height}+{r.left}+{r.top} for {w}x{h}')


SENSORS = ('gc05a2 1-0037', 'gc05a2 1-003f')


def open_cameras(cams, count):
    """Queues of `count` empty buffers for the front cameras in `cams`, which are routed to their video nodes."""
    cmds = [['-r']]
    for cam in cams:
        chain = [f'msm_csiphy{cam}', f'msm_csid{cam}', f'msm_vfe{cam}_rdi0']
        cmds += [['-l', f'"{a}":1->"{b}":0[1]'] for a, b in zip(chain, chain[1:])] + [
            ['-V', f'"{e}":0[fmt:SGRBG10_1X10/{WIDTH}x{HEIGHT}]'] for e in [SENSORS[cam]] + chain]
    media = next((m for m in sorted(glob.glob('/dev/media*')) if 'msm_csiphy0' in subprocess.run(
        ['media-ctl', '-d', m, '-p'], capture_output=True, text=True).stdout), None)
    if media is None:
        raise FileNotFoundError('no media device of the camera')
    for c in cmds:
        subprocess.run(['media-ctl', '-d', media] + c, check=True)
    queues = []
    try:
        for cam in cams:
            q = Queue(('/dev/video0', '/dev/video4')[cam], VIDEO_CAPTURE_MPLANE)
            queues.append(q)
            stride = q.set_format(WIDTH, HEIGHT, FMT_SGRBG10P)
            if stride != STRIDE:
                raise ValueError(f'{q.path}: {stride} bytes per line')
            for i in range(q.allocate(count)):
                q.queue(i)
        return queues
    except BaseException:
        close_all([(q.close,) for q in queues])
        raise


def camera_frame(cam, skip):
    """The raw frame after `skip` frames of front camera 0 or 1."""
    q, = open_cameras([cam], 4)
    try:
        q.stream(True)
        for _ in range(skip):
            q.queue(q.dequeue().index)
        d = q.dequeue()
        if d.error:
            raise OSError(f'{q.path}: the frame has an error')
        return q.maps[d.index][:STRIDE * HEIGHT]
    finally:
        q.close()


class Ope:
    """The OPE's three queues, set up for one output size. fps sets the clock the driver asks for."""

    def __init__(self, w, h, fps):
        n = nodes()
        missing = [e for e in ('ope_input', 'ope_params', 'ope_disp_output', 'ope_proc', 'ope_disp') if e not in n]
        if missing:
            raise FileNotFoundError(f'no {", ".join(missing)}: the OPE is not probed')
        self.queues = []
        try:
            for name, t in (('ope_input', VIDEO_OUTPUT_MPLANE), ('ope_params', META_OUTPUT),
                            ('ope_disp_output', VIDEO_CAPTURE_MPLANE)):
                self.queues.append(Queue(n[name], t))
            self.src, self.par, self.dst = self.queues
            stride = self.src.set_format(WIDTH, HEIGHT, FMT_SGRBG10P)
            if stride != STRIDE:
                raise ValueError(f'{self.src.path}: {stride} bytes per line')
            self.src.ioctl(S_PARM, StreamParm(type=self.src.type, numerator=1, denominator=fps))
            set_pad(n['ope_proc'], 0, WIDTH, HEIGHT, SGRBG10_1X10)
            set_rect(n['ope_proc'], 0, SEL_CROP, WIDTH, HEIGHT)
            set_rect(n['ope_proc'], 2, SEL_COMPOSE, w, h)
            set_pad(n['ope_proc'], 2, w, h, YUYV8_1_5X8)
            set_pad(n['ope_disp'], 0, w, h, YUYV8_1_5X8)
            self.stride = self.dst.set_format(w, h, FMT_NV12)
            self.bytes = self.stride * h * 3 // 2
        except BaseException:
            self.close()
            raise

    def close(self):
        close_all([(q.close,) for q in reversed(self.queues)])


def ope_frame(raw, params, w, h, fps):
    """(NV12 data, stride, seconds) of one frame."""
    ope = Ope(w, h, fps)
    try:
        for q in ope.queues:
            q.allocate(1)
        # the job starts when input and output both stream, and takes the parameters queued by then
        ope.par.queue(data=params)
        ope.dst.queue()
        ope.src.queue(data=raw)
        ope.par.stream(True)
        ope.dst.stream(True)
        t0 = time.monotonic()
        ope.src.stream(True)
        bad = ope.dst.dequeue().error
        t = time.monotonic() - t0
        if ope.par.dequeue().error:
            raise OSError('the driver refused the parameters')
        if bad:
            raise OSError('the OPE reported an error for the frame (dmesg)')
        return ope.dst.maps[0][:ope.bytes], ope.stride, t
    finally:
        ope.close()


class SensorControls:
    """Exposure and gain of one front camera; close() puts back what it found."""

    def __init__(self, cam):
        self.path = nodes()[SENSORS[cam]]
        q = {c: subdev(self.path, QUERYCTRL, QueryCtrl(id=c)) for c in (CID_EXPOSURE, CID_ANALOGUE_GAIN)}
        self.found = [subdev(self.path, G_CTRL, Control(id=c)).value for c in q]
        self.now = Sensor(*self.found, q[CID_EXPOSURE].maximum, q[CID_ANALOGUE_GAIN].minimum,
                          q[CID_ANALOGUE_GAIN].maximum)

    def set(self, exposure, gain):
        for cid, old, new in ((CID_EXPOSURE, self.now.exposure, exposure),
                              (CID_ANALOGUE_GAIN, self.now.gain, gain)):
            if new != old:
                subdev(self.path, S_CTRL, Control(id=cid, value=new))
        self.now = self.now._replace(exposure=exposure, gain=gain)

    def close(self):
        # both, whatever a set() that failed halfway left
        close_all([(subdev, self.path, S_CTRL, Control(id=c, value=v))
                   for c, v in zip((CID_EXPOSURE, CID_ANALOGUE_GAIN), self.found)])


CAMERA_BUFFERS, OPE_BUFFERS = 6, 4
ADJUST_EVERY = 4                         # frames of a camera: a new exposure shows two to three frames later
Frame = collections.namedtuple('Frame', 'cam sequence taken sent done')     # camera, its count, times in s


def ope_stream(cams, count, w, h, fps, blocks, digital=1.0, auto=True, copy=False, sink=None):
    """Sends the cameras' frames through the OPE until `count` have come out.

    Returns ([Frame], {camera: (NV12 data, stride) of its last frame}, {camera: its frames with an error, which are
    left out}). blocks: parameter blocks sent once,
    besides the white balance of every frame; sink(cam, data, stride) gets every frame; copy: hand the frames
    over through a copy instead of the camera's own buffers."""
    frames, last, sent, fds, sensors = [], {}, collections.deque(), {}, {}
    bad, bad_run = collections.Counter(), collections.Counter()
    queues, ope = open_cameras(cams, CAMERA_BUFFERS), None
    try:
        ope = Ope(w, h, fps)
        gains = {c: NEUTRAL for c in cams}
        if auto:
            sensors = {c: SensorControls(c) for c in cams}
        # OPE input buffer <-> (camera, its buffer)
        slots = [(c, i) for c, q in enumerate(queues) for i in range(len(q.maps))]
        ope.src.allocate(len(slots), MEMORY_MMAP if copy else MEMORY_DMABUF)
        if not copy:
            for slot, (c, i) in enumerate(slots):
                fds[slot] = queues[c].export(i)
        free = list(range(ope.par.allocate(len(slots))))
        for i in range(ope.dst.allocate(OPE_BUFFERS)):
            ope.dst.queue(i)
        for q in (ope.par, ope.dst, ope.src):
            q.stream(True)
        poll, by_fd = select.poll(), {}
        for q in queues + ope.queues:
            by_fd[q.fd] = q
            # the OPE's own inputs are ready whenever nothing is queued: they are emptied with each result
            if q in queues or q is ope.dst:
                poll.register(q.fd, q.ready_event())
        for q in queues:
            q.stream(True)
        while len(frames) < count:
            ready = poll.poll(TIMEOUT * 1000)
            if not ready:
                raise TimeoutError(f'no frame after {TIMEOUT} s, {len(sent)} in the OPE, {len(frames)} done')
            for fd, event in ready:
                q = by_fd[fd]
                if not event & select.POLLIN:
                    raise OSError(f'{q.path}: poll says {event:#x}')
                d = q.dequeue()
                if q is ope.dst:
                    now = time.monotonic()
                    cam, sequence, taken, t = sent.popleft()
                    p, s = ope.par.dequeue(), ope.src.dequeue()
                    if d.error or p.error or s.error:
                        raise OSError(f'frame {len(frames)}: the OPE reported an error (dmesg)')
                    free.append(p.index)
                    c, i = slots[s.index]
                    queues[c].queue(i)
                    frames.append(Frame(cam, sequence, taken, t, now))
                    if sink:
                        sink(cam, ope.dst.maps[d.index][:ope.bytes], ope.stride)
                    if len(frames) > count - 2 * len(cams):
                        last[cam] = ope.dst.maps[d.index][:ope.bytes], ope.stride
                    ope.dst.queue(d.index)
                    continue
                c = queues.index(q)
                cam, raw = cams[c], q.maps[d.index]
                if d.error:
                    bad[cam] += 1
                    bad_run[cam] += 1
                    if bad_run[cam] == CAMERA_BUFFERS:
                        raise OSError(f'{q.path}: {CAMERA_BUFFERS} frames with an error in a row (dmesg)')
                    q.queue(d.index)
                    continue
                bad_run[cam] = 0
                if auto and d.sequence % ADJUST_EVERY == 0:
                    gains[cam], *exposure = auto_adjust(sample_blocks(raw), sensors[cam].now)
                    sensors[cam].set(*exposure)
                # one parameter buffer per frame, ahead of it, so that each frame gets its camera's white balance
                ope.par.queue(free.pop(0), params_buffer([wb_block(*(g * digital for g in gains[cam]))] + blocks))
                blocks = []
                slot = slots.index((c, d.index))
                sent.append((cam, d.sequence, d.time, time.monotonic()))
                if copy:
                    ope.src.queue(slot, data=raw[:STRIDE * HEIGHT])
                else:
                    ope.src.queue(slot, dmabuf=fds[slot], used=STRIDE * HEIGHT)
        return frames, last, bad
    finally:
        # the cameras first: they write into buffers the OPE reads
        close_all([(q.close,) for q in queues] + ([(ope.close,)] if ope else []) +
                  [(os.close, fd) for fd in fds.values()] + [(s.close,) for s in sensors.values()])


def stream_report(cams, frames, bad):
    """Lines of text for the results of ope_stream(): rate and lost frames of every camera, time per frame."""
    def ms(values):
        v = sorted(values)
        return 'median %.1f, 95%% %.1f, max %.1f ms' % tuple(
            1000 * x for x in (v[len(v) // 2], v[min(len(v) * 95 // 100, len(v) - 1)], v[-1]))

    def rate(n, seconds):
        return (n - 1) / seconds if n > 1 and seconds > 0 else 0

    lines = []
    for cam in cams:
        own = [f for f in frames if f.cam == cam]
        if not own:
            lines.append('camera %d: 0 frames, %d frames with an error' % (cam, bad[cam]))
            continue
        steps = [b.sequence - a.sequence for a, b in zip(own, own[1:])]
        lines.append('camera %d: %d frames, %.2f fps, %d lost in %d gaps, %d frames with an error' % (
            cam, len(own), rate(len(own), own[-1].done - own[0].done), sum(steps) - len(steps),
            sum(s > 1 for s in steps), bad[cam]))
    lines.append('OPE: %d frames, %.2f fps' % (len(frames), rate(len(frames), frames[-1].done - frames[0].done)))
    # a frame that waited behind another one starts when that one is done
    lines.append('time in the OPE: ' + ms([b.done - max(a.done, b.sent) for a, b in zip(frames, frames[1:])]
                                          or [frames[0].done - frames[0].sent]))
    lines.append('from the camera\'s timestamp to the result: ' + ms(f.done - f.taken for f in frames))
    return lines


def size(text):
    w, _, h = text.partition('x')
    w, h = int(w), int(h)
    if w % 2 or h % 2 or not (24 <= w <= WIDTH and 16 <= h <= HEIGHT):
        raise argparse.ArgumentTypeError(f'even sizes from 24x16 to {WIDTH}x{HEIGHT}')
    return w, h


def stream_main(a, blocks):
    w, h = a.size
    cams = [0, 1] if a.camera == 'both' else [int(a.camera)]
    text = sys.stderr if a.nv12 == '-' else sys.stdout
    out = sys.stdout.buffer if a.nv12 == '-' else open(a.nv12, 'wb') if a.nv12 else None

    def write(cam, data, stride):
        for plane in nv12_rows(data, stride, w, h):
            out.write(plane.tobytes())

    try:
        frames, last, bad = ope_stream(cams, a.stream, w, h, a.fps or 30 * len(cams), blocks, a.gain, not a.fixed,
                                  a.copy, write if out else None)
    finally:
        if out:
            out.flush()
    print('\n'.join(stream_report(cams, frames, bad)), file=text)
    for cam, (data, stride) in last.items():
        y, c = nv12_rows(data, stride, w, h)
        print('camera %d, last frame: mean Y %.1f Cb %.1f Cr %.1f' % (
            cam, y.mean(), c[:, :, 0].mean(), c[:, :, 1].mean()), file=text)
        if a.out:
            root, ext = os.path.splitext(a.out)
            write_png(f'{root}-cam{cam}{ext}' if len(cams) > 1 else a.out, nv12_rgb(y, c))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    s = ap.add_mutually_exclusive_group(required=True)
    s.add_argument('--raw', help='2592x1944 packed SGRBG10 frame')
    s.add_argument('--camera', choices=('0', '1', 'both'), help='take the frame from this front camera')
    ap.add_argument('--stream', type=int, metavar='N', help='N frames of the camera, one after the other')
    ap.add_argument('--skip', type=int, default=10, help='camera frames to drop first (default 10)')
    ap.add_argument('--save-raw', help='keep the raw frame')
    ap.add_argument('--size', type=size, default=(WIDTH, HEIGHT), help='output size (default 2592x1944)')
    ap.add_argument('--gain', type=float, default=1.0, help='digital gain on top of the white balance')
    ap.add_argument('--blocks', default='wb,cc,gamma', help='parameter blocks to send (default wb,cc,gamma)')
    ap.add_argument('--fps', type=int, help='frame rate the clock is chosen for: up to 30 200 MHz, up to 40 266.6 MHz, '
                    'up to 73 480 MHz (default 10, and 30 for each camera with --stream)')
    ap.add_argument('--fixed', action='store_true', help='--stream: leave exposure, gain and white balance alone')
    ap.add_argument('--copy', action='store_true', help='--stream: copy the frames instead of sharing the buffers')
    ap.add_argument('--cpu', action='store_true', help='make the reference picture without the OPE')
    ap.add_argument('--out', help='PNG')
    ap.add_argument('--nv12', help='NV12 without line padding (- with --stream: standard output)')
    a = ap.parse_args(argv)
    if np is None:
        sys.exit('needs python3-numpy')
    blocks = a.blocks.split(',')
    if set(blocks) - {'wb', 'cc', 'gamma'}:
        ap.error('--blocks takes wb, cc and gamma')
    if a.cpu and a.nv12:
        ap.error('--cpu writes no NV12')
    make = {'wb': lambda: wb_block(*gains), 'cc': ccm_block, 'gamma': gamma_block}
    if a.stream is not None:
        if a.stream < 1 or a.raw or a.cpu or a.save_raw or 'wb' not in blocks:
            ap.error('--stream takes at least one frame of a camera, with the wb block, and no --cpu or --save-raw')
        if a.camera == 'both' and a.nv12:
            ap.error('--nv12 takes the frames of one camera')
        return stream_main(a, [make[b]() for b in blocks if b != 'wb'])
    if a.camera == 'both' or a.fixed or a.copy or a.nv12 == '-':
        ap.error('--camera both, --fixed, --copy and --nv12 - are for --stream')
    if a.raw:
        with open(a.raw, 'rb') as f:
            raw = f.read()
    else:
        raw = camera_frame(int(a.camera), a.skip)
    if len(raw) != STRIDE * HEIGHT:
        sys.exit(f'{len(raw)} bytes instead of {STRIDE * HEIGHT}')
    if a.save_raw:
        with open(a.save_raw, 'wb') as f:
            f.write(raw)
    px = unpack10(raw)
    gains = [g * a.gain for g in grey_world(bayer_blocks(px))]
    print('gains r %.3f g %.3f b %.3f' % tuple(gains))
    if a.cpu:
        rgb = cpu_picture(px, gains)
    else:
        w, h = a.size
        data, stride, t = ope_frame(raw, params_buffer([make[b]() for b in blocks]), w, h, a.fps or 10)
        print(f'{w}x{h} in {t * 1000:.1f} ms')
        y, c = nv12_rows(data, stride, w, h)
        print('mean Y %.1f Cb %.1f Cr %.1f' % (y.mean(), c[:, :, 0].mean(), c[:, :, 1].mean()))
        if a.nv12:
            with open(a.nv12, 'wb') as f:
                f.write(y.tobytes() + c.tobytes())
        rgb = nv12_rgb(y, c)
    if a.out:
        write_png(a.out, rgb)


if __name__ == '__main__':
    main()
