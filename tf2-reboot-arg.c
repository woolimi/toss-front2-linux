/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * tf2-reboot-arg <argument>: restart with an argument for the kernel's reboot-mode drivers, which busybox
 * reboot cannot pass. "bootloader" makes the PM6125 PON driver leave the reason that stops ABL in
 * fastboot. tf2-reboot -f bootloader runs it, with the watchdog armed. No libc: build.sh and
 * lib/tf2-net.sh link it with -nostdlib -static.
 */
static long call(long n, long a, long b, long c, long d)
{
	register long x8 __asm__("x8") = n;
	register long x0 __asm__("x0") = a;
	register long x1 __asm__("x1") = b;
	register long x2 __asm__("x2") = c;
	register long x3 __asm__("x3") = d;

	__asm__ volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3) : "memory", "cc");
	return x0;
}

/* reads argc and argv from the stack the kernel sets up */
__asm__(".globl _start\n_start:\n\tldr x0, [sp]\n\tadd x1, sp, #8\n\tb start\n");

__attribute__((used, noreturn)) void start(long argc, char **argv)
{
	long r = 64;                                            /* usage */

	if (argc == 2 && argv[1][0]) {
		call(81, 0, 0, 0, 0);                           /* sync */
		r = call(142, 0xfee1dead, 672274793, 0xa1b2c3d4, (long)argv[1]);       /* reboot, RESTART2 */
		r = r ? 1 : 0;
	}
	for (;;)
		call(93, r, 0, 0, 0);                           /* exit */
}
