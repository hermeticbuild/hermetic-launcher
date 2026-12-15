// Freestanding Linux entry and system calls. The initial stack is
// argc, argv[], null, envp[], null, followed by the auxiliary vector.
#pragma once
#if defined(__x86_64__)
asm(".text\n.globl _start\n_start: mov %rsp,%rdi; call start_linux; ud2");
enum {
  Read = 0,
  Write = 1,
  Close = 3,
  Seek = 8,
  Map = 9,
  Exec = 59,
  Exit = 60,
  Cwd = 79,
  Open = 257,
  Access = 269
};
static inline long call(long n, long a = 0, long b = 0, long c = 0, long d = 0,
                        long e = 0, long f = 0) {
  register long x asm("r10") = d, y asm("r8") = e, z asm("r9") = f;
  asm volatile("syscall"
               : "+a"(n)
               : "D"(a), "S"(b), "d"(c), "r"(x), "r"(y), "r"(z)
               : "rcx", "r11", "memory");
  return n;
}
#elif defined(__aarch64__) || (defined(__riscv) && __riscv_xlen == 64)
// Both architectures use the asm-generic Linux syscall numbers.
enum {
  Read = 63,
  Write = 64,
  Close = 57,
  Seek = 62,
  Map = 222,
  Exec = 221,
  Exit = 93,
  Cwd = 17,
  Open = 56,
  Access = 48
};
#ifdef __aarch64__
asm(".text\n.globl _start\n_start: mov x0,sp; bl start_linux; brk #0");
static inline long call(long n, long a = 0, long b = 0, long c = 0, long d = 0,
                        long e = 0, long f = 0) {
  register long x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c,
                   x3 asm("x3") = d, x4 asm("x4") = e, x5 asm("x5") = f,
                   x8 asm("x8") = n;
  asm volatile("svc 0"
               : "+r"(x0)
               : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5), "r"(x8)
               : "memory", "cc");
  return x0;
}
#else
// Set gp before the linker can relax other address loads relative to it.
asm(".text\n.globl _start\n_start:\n.option push\n.option norelax\n"
    "la gp, __global_pointer$\n.option pop\nmv a0,sp\ncall "
    "start_linux\nebreak");
static inline long call(long n, long a = 0, long b = 0, long c = 0, long d = 0,
                        long e = 0, long f = 0) {
  register long a0 asm("a0") = a, a1 asm("a1") = b, a2 asm("a2") = c,
                   a3 asm("a3") = d, a4 asm("a4") = e, a5 asm("a5") = f,
                   a7 asm("a7") = n;
  asm volatile("ecall"
               : "+r"(a0)
               : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a5), "r"(a7)
               : "memory");
  return a0;
}
#endif
#elif defined(__arm__) && defined(__ARM_PCS_VFP)
asm(".text\n.arm\n.globl _start\n_start: mov r0,sp; bl start_linux; udf #0");
enum {
  Read = 3,
  Write = 4,
  Close = 6,
  Map = 192,
  Exec = 11,
  Exit = 1,
  Cwd = 183,
  Open = 322,
  Access = 334
};
static inline long call(long n, long a = 0, long b = 0, long c = 0, long d = 0,
                        long e = 0, long f = 0) {
  register long r0 asm("r0") = a, r1 asm("r1") = b, r2 asm("r2") = c,
                   r3 asm("r3") = d, r4 asm("r4") = e, r5 asm("r5") = f,
                   r7 asm("r7") = n;
  asm volatile("svc 0"
               : "+r"(r0)
               : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7)
               : "memory", "cc");
  return r0;
}
#elif defined(__s390x__)
asm(".text\n.globl _start\n_start: lgr %r2,%r15; aghi %r15,-160; brasl "
    "%r14,start_linux");
enum {
  Read = 3,
  Write = 4,
  Close = 6,
  Seek = 19,
  Map = 90,
  Exec = 11,
  Exit = 1,
  Cwd = 183,
  Open = 288,
  Access = 300
};
static inline long call(long n, long a = 0, long b = 0, long c = 0,
                        long d = 0) {
  register long r1 asm("1") = n, r2 asm("2") = a, r3 asm("3") = b,
                   r4 asm("4") = c, r5 asm("5") = d;
  asm volatile("svc 0"
               : "+d"(r2)
               : "d"(r1), "d"(r3), "d"(r4), "d"(r5)
               : "memory", "cc");
  return r2;
}
#else
#error Unsupported Linux architecture or ABI
#endif

using Handle = long;
static void *map(usize n, int prot, int flags, Handle fd) {
#ifdef __s390x__
  long args[] = {0, long(n), prot, flags, fd, 0};
  long p = call(Map, long(args));
#else
  long p = call(Map, 0, n, prot, flags, fd, 0);
#endif
  return usize(p) >= usize(-4095) ? nullptr : (void *)p;
}
static void *allocate(usize n) { return map(n, 3, 0x22, -1); }
static Str mapManifest(Handle fd, usize &size) {
#ifdef __arm__
  // The 32-bit _llseek syscall returns a 64-bit offset through a pointer.
  unsigned long long n;
  if (call(140, fd, 0, 0, long(&n), 2) || !n || n > ~usize(0))
    return nullptr;
#else
  long n = call(Seek, fd, 0, 2);
  if (n <= 0)
    return nullptr;
#endif
  size = usize(n);
  return (Str)map(size, 1, 2, fd); // PROT_READ, MAP_PRIVATE
}
[[noreturn]] static void finish(int status) {
  call(Exit, status);
  __builtin_unreachable();
}
static Handle openFile(const char *p, bool write) {
  return call(Open, -100, long(p), write ? 65 : 0, 0755);
}
static long transfer(Handle fd, void *p, usize n, bool write) {
  long result;
  do {
    result = call(write ? Write : Read, fd, long(p), n);
  } while (result == -4);
  return result;
}
static void closeFile(Handle fd) { call(Close, fd); }
static bool exists(const char *p) {
  return call(Access, -100, long(p), 0) == 0;
}
static bool cwd(char *p, usize n) {
  long r = call(Cwd, long(p), n);
  if (r == -34)
    return false; // ERANGE
  if (r <= 0)
    fail("cannot get working directory");
  return true;
}
static int execute(const char *file, const char **args, const char **env) {
  return -call(Exec, long(file), long(args), long(env));
}
