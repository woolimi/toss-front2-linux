/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Split of a scaled frame into the vertical stripes the OPE processes.
 *
 * Every stripe uses the frame's own scale. It is described by the output pixels it writes and the input
 * they are made from, so stripes may read a few input pixels twice, and the scalers may produce a few
 * more pixels than the stripe writes (the crop after them drops those).
 */
#ifndef _OPE_SPLIT_H_
#define _OPE_SPLIT_H_

#include <linux/math.h>
#include <linux/math64.h>
#include <linux/minmax.h>
#include <linux/types.h>

struct ope_span {
	u32 src_x;	/* first input pixel */
	u32 src_w;	/* input pixels */
	u32 dst_x;	/* first output pixel */
	u32 dst_w;	/* output pixels */
	u32 phase;	/* where output pixel dst_x starts after src_x: input pixels with 21 fractional bits */
};

/* End of the input that the output pixels before dst_x are made from */
static u32 ope_split_end(u32 dst_x, u32 src, u32 dst, u32 src_align)
{
	return min(src, roundup(DIV_ROUND_UP(dst_x * src, dst), src_align));
}

/*
 * n spans, or 0 if it does not work out. Each ends where the input position is closest above a multiple of
 * src_align, exactly on it if the scale has such a place within reach.
 * @reserve: output pixels each of the spans still to come is counted on to write
 */
static unsigned int ope_split_n(u32 src, u32 dst, u32 src_align, u32 dst_align, u32 min_w, u32 max_w,
				struct ope_span *spans, unsigned int n, u32 reserve)
{
	u32 min_out = roundup(DIV_ROUND_UP(min_w * dst, src), dst_align);
	u32 max_out = rounddown(max_w * dst / src, dst_align);
	u32 x = 0;

	for (unsigned int i = 0; i < n; i++) {
		u32 src_x = rounddown(x * src / dst, src_align);
		u32 first = dst, last = dst, best = 0, best_rest = 0;
		u32 left = n - 1 - i;

		if (left) {
			if (dst < x + min_out + left * min_out)
				return 0;
			last = min(x + max_out, dst - left * min_out);
			first = x + min_out;
			if (dst > left * reserve)
				first = max(first, dst - left * reserve);
		}

		for (u32 end = last; end >= first; end -= dst_align) {
			u32 w = ope_split_end(end, src, dst, src_align) - src_x;
			u32 rest = end * src % (src_align * dst);

			if (w < min_w || w > max_w || (best && rest >= best_rest))
				continue;
			best = end;
			best_rest = rest;
			if (!rest)
				break;
		}
		if (!best)
			return 0;

		spans[i].src_x = src_x;
		spans[i].src_w = ope_split_end(best, src, dst, src_align) - src_x;
		spans[i].dst_x = x;
		spans[i].dst_w = best - x;
		spans[i].phase = div_u64((u64)(x * src - src_x * dst) << 21, dst);
		x = best;
	}

	return n;
}

/*
 * ope_split - split src input pixels, scaled to dst, into as few spans as possible
 * @src_align: input pixels that are fetched together; spans start at a multiple of it
 * @dst_align: output pixels that share a chroma sample; spans start and end at a multiple of it
 * @min_w, @max_w: input width of a span
 *
 * Returns the number of spans, 0 if the sizes cannot be done.
 */
static unsigned int ope_split(u32 src, u32 dst, u32 src_align, u32 dst_align, u32 min_w, u32 max_w,
			      struct ope_span *spans, unsigned int max_spans)
{
	u32 sure, most;

	if (!dst || dst > src || dst % dst_align || src < min_w)
		return 0;

	/* What a span can write wherever it starts, and when it starts and ends exactly on src_align */
	sure = rounddown((max_w - 2 * src_align) * dst / src, dst_align);
	most = rounddown(max_w * dst / src, dst_align);

	for (unsigned int n = DIV_ROUND_UP(src, max_w); n <= max_spans; n++)
		if (ope_split_n(src, dst, src_align, dst_align, min_w, max_w, spans, n, sure) ||
		    ope_split_n(src, dst, src_align, dst_align, min_w, max_w, spans, n, most))
			return n;

	return 0;
}

#endif /* _OPE_SPLIT_H_ */
