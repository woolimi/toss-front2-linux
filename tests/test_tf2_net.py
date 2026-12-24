# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for lib/tf2-net.sh: tcmd against a fake busybox telnetd, and that both scripts use it."""
import os
import shlex
import socket
import struct
import subprocess
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')
LIB = os.path.join(ROOT, 'lib', 'tf2-net.sh')


class FakeTelnetd(threading.Thread):
    """Prompt '# ', echo each line back like a tty, run the two lines tcmd sends as one sh session."""

    def __init__(self, mode=''):
        super().__init__(daemon=True)
        self.mode = mode          # 'silent': never answer the command; 'close': hang up after the prompt;
                                  # 'reset': the same with a reset; 'drop': reset once the command is there
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.srv.settimeout(10)
        self.port = self.srv.getsockname()[1]

    def run(self):
        with self.srv:
            try:
                c, _ = self.srv.accept()
            except socket.timeout:
                return
            with c:
                c.sendall(b'\x1b[6n~ # ')
                if self.mode in ('reset', 'drop'):   # SO_LINGER 0: close() resets the connection
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                if self.mode == 'drop':
                    c.recv(1)
                if self.mode in ('close', 'reset', 'drop'):
                    return
                buf = b''
                while buf.count(b'\n') < 2:
                    d = c.recv(4096)
                    if not d:
                        return
                    buf += d
                if self.mode == 'silent':
                    c.recv(1)
                    return
                lines = buf.decode().split('\n')[:2]
                out = subprocess.run(['sh', '-c', '\n'.join(lines)], capture_output=True).stdout
                c.sendall(b''.join(l.encode() + b'\r\n' for l in lines))   # tty echo
                c.sendall(out.replace(b'\n', b'\r\n') + b'~ # ')
                c.recv(1)


def tcmd(cmd, mode='', timeout=5, patch=''):
    """patch: Python that the client runs first, to make a socket call fail for certain."""
    d = FakeTelnetd(mode)
    d.start()
    script = f'source {shlex.quote(LIB)}; TELNET_PORT={d.port}; tcmd 127.0.0.1 {shlex.quote(cmd)} {timeout}'
    with tempfile.TemporaryDirectory() as site:
        with open(os.path.join(site, 'sitecustomize.py'), 'w') as f:
            f.write(patch)
        p = subprocess.run(['bash', '-c', script], env=dict(os.environ, PYTHONPATH=site), capture_output=True, text=True, timeout=30)
    d.join(0 if patch else 5)
    return p.returncode, p.stdout, p.stderr


class TcmdTest(unittest.TestCase):

    def test_output_and_status(self):
        rc, out, _ = tcmd('echo hello; echo world; (exit 3)')
        self.assertEqual((rc, out), (3, 'hello\nworld\n'))

    def test_empty_output(self):
        rc, out, _ = tcmd('true')
        self.assertEqual((rc, out), (0, ''))

    def test_timeout(self):
        rc, _, err = tcmd('sleep 0', mode='silent', timeout=1)
        self.assertNotEqual(rc, 0)
        self.assertIn('telnet: timeout', err)

    def test_connection_closed(self):
        for mode in ('close', 'reset', 'drop'):
            with self.subTest(mode):
                rc, _, err = tcmd('true', mode=mode)
                self.assertEqual((rc, err), (1, 'telnet: connection closed\n'))

    def test_connection_lost_in_a_socket_call(self):
        for call, error, said in (('create_connection', 'ConnectionResetError()', 'connection closed'),
                                  ('socket.sendall', 'BrokenPipeError()', 'connection closed'),
                                  ('socket.sendall', 'OSError(41, "EPROTOTYPE")', 'connection closed'),
                                  ('socket.sendall', 'socket.timeout()', 'timeout sending the command'),
                                  ('socket.recv', 'ConnectionResetError()', 'connection closed'),
                                  ('socket.recv', 'OSError(65, "EHOSTUNREACH")', 'connection closed')):
            with self.subTest(call=call, error=error):
                rc, _, err = tcmd('true', patch=f'import socket\ndef fail(*a, **k): raise {error}\nsocket.{call} = fail\n')
                self.assertEqual((rc, err), (1, f'telnet: {said}\n'))

    def test_refused_is_not_closed(self):
        rc, _, err = tcmd('true', patch='import socket\ndef fail(*a, **k): raise ConnectionRefusedError()\nsocket.create_connection = fail\n')
        self.assertEqual(rc, 1)
        self.assertIn('ConnectionRefusedError', err)
        self.assertNotIn('connection closed', err)


class ScriptsUseLibTest(unittest.TestCase):

    def test_one_copy_of_the_helpers(self):
        for name in ('flash-lan.sh', 'install-rootfs.sh', 'slot-b.sh'):
            with open(os.path.join(ROOT, name)) as f:
                src = f.read()
            self.assertIn('lib/tf2-net.sh', src, name)
            for fn in ('tcmd() {', 'find_device() {', 'sshc() {', 'alive() {', 'wait_reboot() {', 'send_image() {'):
                self.assertNotIn(fn, src, f'{name} defines {fn} again')

    def test_lib_provides_what_flash_lan_uses(self):
        p = subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; '
                            'declare -F tcmd sshc find_device alive port_open to_rescue wait_reboot reboot_armed '
                            'install_flash_helper part_dev send_image write_image prepare_return fb return_to_a set_rescue_once boot_rootfs >/dev/null && '
                            'echo "$TF2_USER $USB_IP [$LAN_MAC] $TOOLS"'], capture_output=True, text=True)
        tools = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$TOOLS_DIR"'], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout
        # no device's own MAC in the repository: the LAN lookup is off until LAN_MAC is set
        self.assertEqual(p.stdout.strip(), f'ubuntu 172.16.42.1 [] {tools}', p.stderr)

    def test_usb_host_iface_is_the_link_s_hardware_port(self):
        ports = ('Hardware Port: Wi-Fi\\nDevice: en0\\nEthernet Address: x\\n\\n'
                 'Hardware Port: toss-front2-linux\\nDevice: en12\\nEthernet Address: y\\n')
        p = subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS=Darwin; '
                            f'networksetup() {{ printf "{ports}"; }}; usb_host_iface'],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.stdout, 'en12\n', p.stderr)

    def test_usb_host_iface_on_linux_is_the_interface_with_the_host_mac(self):
        links = ('1: lo: <LOOPBACK,UP> mtu 65536 qdisc noqueue state UNKNOWN link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00\\n'
                 '3: wlp1s0: <BROADCAST,UP> mtu 1500 qdisc noqueue state UP link/ether 0e:11:22:33:44:5d brd ff:ff:ff:ff:ff:ff\\n'
                 '7: enx027466320001: <BROADCAST,UP> mtu 1500 qdisc fq_codel state UP link/ether 02:74:66:32:00:01 brd ff:ff:ff:ff:ff:ff\\n')
        def run(mac):
            return subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS=Linux; USB_HOST_ADDR={mac}; '
                                   f'ip() {{ printf "{links}"; }}; usb_host_iface'],
                                  capture_output=True, text=True, timeout=10).stdout
        self.assertEqual(run('02:74:66:32:00:01'), 'enx027466320001\n')
        self.assertEqual(run('02:74:66:32:00:09'), '')   # the gadget is not attached

    def lan_ip(self, mac, os_name='Darwin'):
        arp = ('? (192.0.2.9) at 0e:11:22:33:44:5d on en4 ifscope [ethernet]\\n'
               '? (192.0.2.7) at 2:a:b3:0:5:ff on en4 ifscope [ethernet]\\n'
               '? (192.0.2.8) at (incomplete) on en4 ifscope [ethernet]\\n')
        neigh = ('192.0.2.9 dev wlp1s0 lladdr 0e:11:22:33:44:5d STALE\\n'
                 '192.0.2.7 dev wlp1s0 lladdr 02:0a:b3:00:05:ff REACHABLE\\n'
                 '192.0.2.8 dev wlp1s0 FAILED\\n')
        p = subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS={os_name}; LAN_MAC={mac}; '
                            f'arp() {{ printf "{arp}"; }}; ip() {{ printf "{neigh}"; }}; lan_ip'],
                           capture_output=True, text=True, timeout=10)
        return p.stdout.strip()

    def test_lan_mac_matches_arp_without_leading_zeros(self):
        for os_name in ('Darwin', 'Linux'):
            self.assertEqual(self.lan_ip('02:0A:b3:00:05:ff', os_name), '192.0.2.7', os_name)
            self.assertEqual(self.lan_ip('0e:11:22:33:44:5d', os_name), '192.0.2.9', os_name)

    def test_lan_mac_matches_no_other_address(self):
        for os_name in ('Darwin', 'Linux'):
            self.assertEqual(self.lan_ip('02:0a:b3:00:05:fe', os_name), '', os_name)
            self.assertEqual(self.lan_ip('incomplete', os_name), '', os_name)
            self.assertEqual(self.lan_ip('FAILED', os_name), '', os_name)

    def test_host_nets_leave_out_loopback_and_the_usb_link(self):
        ifc = ('lo0: flags\\n\\tinet 127.0.0.1 netmask 0xff000000\\nen0: flags\\n\\tinet 192.168.7.20 netmask 0xffffff00\\n'
               'en12: flags\\n\\tinet 172.16.42.2 netmask 0xffffff00\\n')
        addr = ('1: lo    inet 127.0.0.1/8 scope host lo\\n3: wlp1s0    inet 192.168.7.20/24 brd 192.168.7.255 scope global\\n'
                '7: enx027466320001    inet 172.16.42.2/24 scope global\\n9: eth1    inet 10.1.2.3/16 scope global\\n'
                '4: docker0    inet 172.17.0.1/16 scope global\\n5: br-1a2b    inet 172.18.0.1/16 scope global\\n'
                '6: virbr0    inet 192.168.122.1/24 scope global\\n8: veth9f    inet 10.9.9.1/24 scope global\\n')
        def run(os_name):
            return subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS={os_name}; '
                                   f'ifconfig() {{ printf "{ifc}"; }}; ip() {{ printf "{addr}"; }}; host_nets'],
                                  capture_output=True, text=True, timeout=10).stdout.split()
        self.assertEqual(run('Darwin'), ['192.168.7'])
        self.assertEqual(run('Linux'), ['10.1.2', '192.168.7'])

    def test_alive_waits_one_second_on_either_host(self):
        def run(os_name):
            return subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS={os_name}; '
                                   'ping() { echo "$*" >> /dev/fd/9; }; alive 192.0.2.1 9>&1'],
                                  capture_output=True, text=True, timeout=10).stdout.strip()
        self.assertEqual(run('Darwin'), '-c1 -t1 192.0.2.1')
        self.assertEqual(run('Linux'), '-c1 -W1 192.0.2.1')   # Linux's -t is the TTL

    def test_port_open(self):
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        def run(p):
            return subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; port_open 127.0.0.1 {p}'],
                                  timeout=10).returncode
        self.assertEqual(run(port), 0)
        srv.close()
        self.assertNotEqual(run(port), 0)

    def wait_usb(self, os_name, has_ip, ports, polls=2, nmcli_rc=0, gone=''):
        """wait_reboot over the USB link: the device answers at the polls-th ping, each sleep is 1 s"""
        code = (f'source {shlex.quote(LIB)}; HOST_OS={os_name}; sleep() {{ SECONDS=$((SECONDS + 1)); }}; '
                f'ready() {{ return 0; }}; n=0; alive() {{ n=$((n+1)); [ $n -gt {polls} ]; }}; '
                # gone: the polls at which the link is away (a second reboot within the wait)
                f'usb_host_iface() {{ case " {gone} " in *" $n "*) ;; *) printf "{ports}" ;; esac; }}; '
                f'usb_host_has_ip() {{ {has_ip}; }}; '
                # the calls go to a file: the functions under test silence their output
                'networksetup() { echo "SET networksetup $*" >> /dev/fd/9; }; '
                f'nmcli() {{ echo "SET nmcli $*" >> /dev/fd/9; return {nmcli_rc}; }}; '
                'tcmd() { echo new; }; wait_reboot 172.16.42.1 old telnet 9>&1')
        p = subprocess.run(['bash', '-c', code], capture_output=True, text=True, timeout=10)
        self.assertIn('back on 172.16.42.1 over telnet', p.stdout)   # the wait itself went through
        return p.stdout, p.stderr

    def test_usb_link_address_is_set_again_only_on_its_interface(self):
        self.assertIn('SET networksetup -setmanual toss-front2-linux 172.16.42.2 255.255.255.0',
                      self.wait_usb('Darwin', 'false', 'en12')[0])
        for os_name in ('Darwin', 'Linux'):
            self.assertNotIn('SET', self.wait_usb(os_name, 'true', 'en12', polls=20)[0])
            self.assertNotIn('SET', self.wait_usb(os_name, 'false', '', polls=20)[0])   # no interface yet

    def test_linux_brings_the_connection_up_once_after_5_s(self):
        # NetworkManager's autoconnect has 5 s; then one nmcli, however long the wait goes on
        self.assertNotIn('SET', self.wait_usb('Linux', 'false', 'enx027466320001', polls=4)[0])
        out, _ = self.wait_usb('Linux', 'false', 'enx027466320001', polls=30)
        self.assertEqual(out.count('SET nmcli -w 5 connection up toss-front2-linux ifname enx027466320001'), 1, out)
        out, err = self.wait_usb('Linux', 'false', 'enx027466320001', polls=30, nmcli_rc=1)
        self.assertEqual(out.count('SET nmcli'), 1, out)
        self.assertIn('nmcli connection up toss-front2-linux failed (docs/manual.md, step 9)', err)
        # the link goes away and comes back: one more try for the new link
        out, _ = self.wait_usb('Linux', 'false', 'enx027466320001', polls=40, gone='15 16 17')
        self.assertEqual(out.count('SET nmcli'), 2, out)

    def test_usb_host_has_ip(self):
        def run(os_name, out):
            return subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; HOST_OS={os_name}; '
                                   f'ifconfig() {{ printf "{out}"; }}; ip() {{ printf "{out}"; }}; usb_host_has_ip en12'],
                                  timeout=10).returncode
        self.assertEqual(run('Darwin', '\\tinet 172.16.42.2 netmask 0xffffff00\\n'), 0)
        self.assertNotEqual(run('Darwin', '\\tinet 172.16.42.20 netmask 0xffffff00\\n'), 0)
        self.assertEqual(run('Linux', '7: enx027466320001    inet 172.16.42.2/24 scope global\\n'), 0)
        self.assertNotEqual(run('Linux', '7: enx027466320001    inet 172.16.42.20/24 scope global\\n'), 0)

    def test_find_device_without_lan_mac_tries_the_usb_link_only(self):
        p = subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; LAN_MAC=; '
                            'alive() { echo "alive $1"; return 1; }; arp() { echo arp; }; ifconfig() { echo ifconfig; }; '
                            'ip() { echo ip; }; find_device; echo "rc=$?"'], capture_output=True, text=True, timeout=10)
        self.assertEqual(p.stdout.split(), ['alive', '172.16.42.1', 'rc=1'], p.stderr)


class TshTest(unittest.TestCase):
    """tsh.sh: OpenBSD nc (Linux) gets -N, so the session ends with the input; macOS's nc has no -N."""

    def nc_args(self, os_name):
        with tempfile.TemporaryDirectory() as d:
            for name, body in (('uname', f'echo {os_name}'), ('nc', f'echo "nc $*" > {d}/nc.args; cat >/dev/null'),
                               ('sleep', ':')):
                with open(os.path.join(d, name), 'w') as f:
                    f.write(f'#!/bin/sh\n{body}\n')
                os.chmod(os.path.join(d, name), 0o755)
            p = subprocess.run([os.path.join(ROOT, 'tsh.sh'), 'true', '0'], capture_output=True, text=True,
                               timeout=10, env=dict(os.environ, PATH=d + ':' + os.environ['PATH']))
            self.assertEqual(p.returncode, 0, p.stderr)
            with open(os.path.join(d, 'nc.args')) as f:
                return f.read().strip()

    def test_nc_options(self):
        self.assertEqual(self.nc_args('Linux'), 'nc -N 172.16.42.1 23')
        self.assertEqual(self.nc_args('Darwin'), 'nc 172.16.42.1 23')


class SlotBOptionsTest(unittest.TestCase):
    """slot-b.sh refuses bad arguments and missing images before it looks for the device."""

    def run_b(self, *args):
        return subprocess.run(['bash', os.path.abspath(os.path.join(ROOT, 'slot-b.sh')), *args],
                              capture_output=True, text=True, timeout=10)

    def test_usage(self):
        for args in ((), ('prove',), ('enter', '--images'), ('return', 'a', 'b'), ('write', '--images')):
            p = self.run_b(*args)
            self.assertEqual(p.returncode, 2, (args, p.stderr))
            self.assertIn('usage: slot-b.sh', p.stderr)

    def test_missing_images_stop_before_the_device(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.run_b('write', '--images', d, '192.0.2.1')
        self.assertEqual(p.returncode, 1)
        self.assertIn('build-stamp missing; nothing done', p.stderr)


STUB_LIB = r"""
USB_IP=172.16.42.1; LAN_MAC=x; TELNET_PORT=23; NEW=; WHY=
log() { echo "$*" >> "$LOG"; }
fails() { case " $FAIL " in *" $1 "*) WHY="$1 failed"; return 0 ;; esac; return 1; }
alive() { :; }
port_open() { ! fails "port$2"; }
to_rescue() { log to_rescue; IP=$1; }
install_flash_helper() { :; }
tcmd() {
  case $2 in
    *boot_id*) echo id ;;
    *build-stamp*) echo STAMP ;;
    *readback*) case $2 in *boot_a*) shasum -a 256 "$IMAGES/img" | cut -d' ' -f1 ;; *) echo x ;; esac ;;
    *devmem*) log bite; ! fails bite ;;
  esac
}
part_dev() { ! fails "part_$2" || die "partition lookup $2"; DEV=/dev/$2; PSIZE=4096; }
send_image() { log "send $3"; }
write_image() { log "write $6"; ! fails "write_$6"; }
set_rescue_once() { log rescue_once; ROOTFS=1; }
wait_reboot() { log wait; ! fails wait || return 1; NEW=$1; }
prepare_return() { log prepare; ! fails prepare; }
return_to_a() { log return_to_a; SET_A=0; ! fails set_active || return 1; SET_A=1; ! fails reboot; }
reboot_armed() { log reboot_armed; }
boot_rootfs() { log boot_rootfs; NEW=$1; }
"""

# slot-mark.py: logs, and answers `active` from the words of SLOTS, one per call (the last one stays)
STUB_MARK = r"""
import os, sys
cmd, d = sys.argv[1], os.environ['IMAGES']
if cmd != 'active':
    open(os.environ['LOG'], 'a').write('mark ' + cmd + '\n')
    sys.exit('mark_' + cmd in os.environ['FAIL'].split())
n = os.path.join(d, 'calls')
i = int(open(n).read()) if os.path.exists(n) else 0
open(n, 'w').write(str(i + 1))
words = os.environ['SLOTS'].split()
word = words[min(i, len(words) - 1)]
sys.exit(1) if word == '-' else print(word)
"""


class SlotScriptsTest(unittest.TestCase):
    """The order of slot-b.sh and flash-lan.sh and what they say when a step fails, with the device
    functions of lib/tf2-net.sh and slot-mark.py replaced by recording ones."""

    def run_script(self, name, *args, active='a', fail=''):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, 'lib'))
            with open(os.path.join(ROOT, name)) as f:
                src = f.read()
            for path, text in ((name, src), ('lib/tf2-net.sh', STUB_LIB), ('slot-mark.py', STUB_MARK),
                               ('build-stamp', 'STAMP\n'), ('log', '')):
                with open(os.path.join(d, path), 'w') as f:
                    f.write(text)
            for img in ('img', 'boot_v4.img', 'vendor_boot_v4.img', 'vendor_boot_rescue.img'):
                with open(os.path.join(d, img), 'wb') as f:
                    f.write(bytes(4096))
            if 'IMAGES' in args:
                args = [d if a == 'IMAGES' else a for a in args]
            log = os.path.join(d, 'log')
            p = subprocess.run(['bash', os.path.join(d, name), *args, '172.16.42.1'], capture_output=True, text=True,
                               timeout=30, env=dict(os.environ, LOG=log, IMAGES=d, SLOTS=active, FAIL=fail))
            with open(log) as f:
                return p.returncode, f.read().splitlines(), p.stderr

    def write_b(self, **kw):
        return self.run_script('slot-b.sh', 'write', '--images', 'IMAGES', **kw)

    def test_write_is_a_fallback_only_after_everything(self):
        rc, log, err = self.write_b()
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(log, ['to_rescue', 'send vendor_boot_b', 'mark fallback-off', 'write boot_b',
                               'write init_boot_b', 'write dtbo_b', 'write vbmeta_b', 'write vendor_boot_b',
                               'mark fallback-on'])

    def test_write_failure_leaves_no_fallback_and_says_so(self):
        for fail in ('write_dtbo_b', 'write_vendor_boot_b'):
            rc, log, err = self.write_b(fail=fail)
            self.assertEqual(rc, 1)
            self.assertNotIn('mark fallback-on', log)
            self.assertIn('is no fallback', err)

    def test_write_stops_when_the_fallback_mark_is_refused(self):
        rc, log, err = self.write_b(fail='mark_fallback-off')
        self.assertEqual((rc, log[-1]), (1, 'mark fallback-off'))
        self.assertNotIn('is no fallback', err)

    def test_write_lookup_failure_changes_nothing(self):
        rc, log, err = self.write_b(fail='part_vbmeta_b')
        self.assertEqual((rc, log), (1, ['to_rescue']))
        self.assertNotIn('no fallback', err)

    def test_write_refuses_from_slot_b(self):
        self.assertEqual(self.write_b(active='b')[:2], (1, ['to_rescue']))

    def test_enter_bites_until_slot_b(self):
        rc, log, err = self.run_script('slot-b.sh', 'enter', active='a a a b')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(log, ['to_rescue', 'mark trial'] + ['rescue_once', 'bite', 'wait'] * 2)

    def test_enter_does_not_bite_on_an_unreadable_slot(self):
        rc, log, err = self.run_script('slot-b.sh', 'enter', active='a a -')
        self.assertEqual((rc, log.count('bite')), (1, 1))
        self.assertIn('could not read the active slot', err)
        self.assertIn('on trial', err)

    def test_enter_failures_name_the_trial(self):
        for fail in ('wait', 'bite'):
            rc, _, err = self.run_script('slot-b.sh', 'enter', fail=fail)
            self.assertEqual(rc, 1)
            self.assertIn('on trial', err)
        rc, log, err = self.run_script('slot-b.sh', 'enter')
        self.assertEqual((rc, log.count('bite')), (1, 10))
        self.assertIn('still slot a after 10 resets', err)

    def test_return(self):
        rc, log, err = self.run_script('slot-b.sh', 'return', active='b a')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(log, ['prepare', 'mark keep-b', 'rescue_once', 'return_to_a', 'wait',
                               'mark fallback-on', 'mark good', 'boot_rootfs'])

    def test_return_stops_when_the_fallback_mark_fails(self):
        rc, log, err = self.run_script('slot-b.sh', 'return', active='b a', fail='mark_fallback-on')
        self.assertEqual((rc, log[-1]), (1, 'mark fallback-on'))
        self.assertIn('marking slot b as the fallback failed', err)

    def test_return_does_not_reboot_a_running_rootfs(self):
        rc, log, err = self.run_script('slot-b.sh', 'return', fail='port23')
        self.assertEqual((rc, log), (1, []))
        self.assertIn('not slot b', err)

    def test_return_failures_name_the_trial(self):
        for active, fail in (('b a', 'reboot'), ('b a', 'mark_good'), ('b -', ''), ('b a', 'wait')):
            rc, _, err = self.run_script('slot-b.sh', 'return', active=active, fail=fail)
            self.assertEqual(rc, 1)
            self.assertIn('on trial', err, fail)

    def test_slot_b_is_the_fallback_before_anything_else(self):
        for script, *args in (('slot-b.sh', 'return'), ('flash-lan.sh', '--images', 'IMAGES')):
            rc, log, err = self.run_script(script, *args, active='b', fail='mark_keep-b')
            self.assertEqual((rc, log[-2:]), (1, ['prepare', 'mark keep-b']), script)

    def test_return_is_prepared_first(self):
        self.assertEqual(self.run_script('slot-b.sh', 'return', active='b', fail='prepare')[:2], (1, ['prepare']))

    def flash(self, **kw):
        return self.run_script('flash-lan.sh', '--images', 'IMAGES', '--trial', **kw)

    def test_flash_from_slot_a(self):
        rc, log, err = self.flash()
        self.assertEqual((rc, err), (0, ''))
        self.assertLess(log.index('mark trial'), log.index('write boot_a'))
        self.assertIn('reboot_armed', log)
        self.assertNotIn('prepare', log)
        self.assertNotIn('mark fallback-on', log)

    def test_flash_from_slot_b(self):
        rc, log, err = self.flash(active='b a')
        self.assertEqual((rc, err), (0, ''))
        self.assertLess(log.index('prepare'), log.index('mark keep-b'))
        self.assertLess(log.index('mark keep-b'), log.index('write boot_a'))
        self.assertLess(log.index('return_to_a'), log.index('mark fallback-on'))
        self.assertNotIn('mark trial', log)

    def test_flash_from_slot_b_stops_when_the_fallback_mark_fails(self):
        rc, log, err = self.flash(active='b a', fail='mark_fallback-on')
        self.assertEqual((rc, log[-1]), (1, 'mark fallback-on'))
        self.assertIn('marking slot b as the fallback failed', err)

    def test_flash_failures_name_the_state(self):
        for active, fail, want in (('a', 'write_boot_a', 'in trial'), ('b', 'write_boot_a', 'still active'),
                                   ('b', 'set_active', 'written and verified'),
                                   ('b', 'reboot', 'written and verified'), ('b a', 'wait', 'in trial')):
            rc, _, err = self.flash(active=active, fail=fail)
            self.assertEqual(rc, 1)
            self.assertIn(want, err, (active, fail))
        rc, log, err = self.flash(active='b', fail='prepare')
        self.assertEqual((rc, log), (1, ['to_rescue', 'prepare']))

    def test_flash_notices_the_fallback(self):
        rc, log, err = self.flash(active='a b')      # the same build stamp answers from slot b
        self.assertEqual(rc, 1)
        self.assertIn('fell back to slot b', err)
        self.assertNotIn('mark good', log)


class ReturnToATest(unittest.TestCase):
    """return_to_a and prepare_return of the real library, with fastboot and telnet replaced."""

    def run_lib(self, code):
        p = subprocess.run(['bash', '-c', f'source {shlex.quote(LIB)}; sleep() {{ :; }}; '
                            f'reboot_armed() {{ echo "armed $3"; }}; {code}; echo "rc=$? SET_A=$SET_A WHY=$WHY"'],
                           capture_output=True, text=True, timeout=30)
        return p.stdout

    def test_order(self):
        out = self.run_lib('fb() { echo "fb $*" >&2; }; return_to_a 172.16.42.1 2>&1')
        self.assertIn('armed bootloader\nfastboot after', out)
        self.assertIn('rc=0 SET_A=1', out)

    def test_no_reboot_after_a_failed_set_active(self):
        out = self.run_lib('fb() { case $2 in set_active:a) return 1 ;; reboot) echo REBOOTED >&2 ;; esac; }; '
                           'return_to_a 172.16.42.1 2>&1')
        self.assertNotIn('REBOOTED', out)
        self.assertIn('rc=1 SET_A=0 WHY=set_active:a failed; the device waits in fastboot', out)

    def test_failed_reboot_reports_slot_a_active(self):
        out = self.run_lib('fb() { [ "$2" != reboot ]; }; return_to_a 172.16.42.1')
        self.assertIn('rc=1 SET_A=1 WHY=slot a is active, but the reboot failed', out)

    def test_no_fastboot(self):
        out = self.run_lib('FASTBOOT_WAIT=0; fb() { return 1; }; return_to_a 172.16.42.1')
        self.assertIn('rc=1 SET_A=0 WHY=ABL\'s fastboot did not show up', out)

    def test_prepare_needs_the_usb_link_and_pyusb(self):
        self.assertIn('needs the micro-USB link', self.run_lib('prepare_return 192.0.2.1'))
        self.assertIn('no Python with pyusb at /nonexistent/edl/.venv', self.run_lib('TOOLS=/nonexistent; prepare_return 172.16.42.1'))

    def test_fb_runs_the_repo_s_pyfastboot(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'edl/.venv/bin'))
            py = os.path.join(d, 'edl/.venv/bin/python')
            with open(py, 'w') as f:
                f.write('#!/bin/sh\n[ -f "$3" ] && echo "$@"\n')
            os.chmod(py, 0o755)
            out = self.run_lib(f'TOOLS={d}; fb cmd set_active:a')
            self.assertRegex(out, r'-W ignore \S+/tools/pyfastboot.py cmd set_active:a')

    def prepare(self, has_tool, docker_rc=0):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'edl/.venv/bin'))
            os.mkdir(os.path.join(d, 'tmp'))
            os.symlink('/bin/sh', os.path.join(d, 'edl/.venv/bin/python'))
            out = self.run_lib(f'TOOLS={d}; mktemp() {{ mkdir {d}/tmp/x; echo {d}/tmp/x; }}; '
                               f'tcmd() {{ case $2 in test*) return {0 if has_tool else 1} ;; mv*) echo installed >&2 ;; esac; }}; '
                               f'docker() {{ echo docker; return {docker_rc}; }}; send_image() {{ echo "send $3"; }}; '
                               'prepare_return 172.16.42.1 2>&1; echo')
            return out, os.listdir(os.path.join(d, 'tmp'))

    def test_prepare_compiles_only_for_a_rescue_without_the_tool(self):
        self.assertNotIn('docker', self.prepare(True)[0])
        out, left = self.prepare(False)
        self.assertNotIn('could not', out)
        self.assertLess(out.index('docker'), out.index('send tf2-reboot-arg'))
        self.assertEqual(left, [])

    def test_prepare_without_docker(self):
        out, left = self.prepare(False, docker_rc=1)
        self.assertNotIn('send', out)
        self.assertIn('WHY=could not compile', out)
        self.assertEqual(left, [])


class FlashLanOptionsTest(unittest.TestCase):
    """flash-lan.sh refuses bad arguments and missing images before it looks for the device."""

    def run_flash(self, *args, cwd=None):
        return subprocess.run(['bash', os.path.abspath(os.path.join(ROOT, 'flash-lan.sh')), *args],
                              capture_output=True, text=True, timeout=10, cwd=cwd)

    def test_unknown_option(self):
        p = self.run_flash('--bogus')
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn('usage: flash-lan.sh [--images <dir>] [--trial] [ip]', p.stderr)

    def test_option_after_the_ip_is_refused(self):
        # a --trial after the ip must not turn into a full flash that marks boot_a good
        p = self.run_flash('192.0.2.1', '--trial')
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn('usage:', p.stderr)

    def test_images_needs_an_existing_directory(self):
        self.assertEqual(self.run_flash('--images').returncode, 2)
        p = self.run_flash('--images', '/nonexistent/tf2-images', '--trial')
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn('no directory /nonexistent/tf2-images', p.stderr)

    def test_missing_images_stop_before_the_device(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, 'boot_v4.img'), 'wb').close()
            open(os.path.join(d, 'build-stamp'), 'w').close()
            # relative to the caller's directory, not the repo
            p = self.run_flash('--images', os.path.basename(d), '--trial', '192.0.2.1', cwd=os.path.dirname(d))
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertIn(os.path.realpath(d) + '/vendor_boot_v4.img missing; nothing done', p.stderr)
            self.assertNotIn('does not answer', p.stderr)


if __name__ == '__main__':
    unittest.main()
