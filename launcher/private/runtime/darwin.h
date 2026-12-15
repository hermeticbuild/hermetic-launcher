// Like the original Darwin launcher, avoid a GOT and a separate 16 KiB
// data segment on arm64. XNU reports positive errno with carry set.
// Darwin can overwrite argument registers across the trap.
#pragma once
using Handle = int;
static inline long trap(long number, long a = 0, long b = 0, long c = 0,
                        long d = 0, long e = 0, long f = 0) {
#if defined(__aarch64__)
  register long x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c,
                   x3 asm("x3") = d, x4 asm("x4") = e, x5 asm("x5") = f,
                   x16 asm("x16") = number;
  asm volatile("svc #0x80\n cneg x0,x0,cs"
               : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3), "+r"(x4), "+r"(x5),
                 "+r"(x16)
               :
               : "cc", "memory");
  return x0;
#else
  number |= 0x2000000;
  register long r10 asm("r10") = d, r8 asm("r8") = e, r9 asm("r9") = f;
  asm volatile("syscall\n jnc 1f\n neg %%rax\n1:"
               : "+a"(number), "+D"(a), "+S"(b), "+d"(c), "+r"(r10), "+r"(r8),
                 "+r"(r9)
               :
               : "rcx", "r11", "memory", "cc");
  return number;
#endif
}
static void *allocate(usize n) {
  long p = trap(197, 0, n, 3, 0x1002, -1, 0); // MAP_ANON | MAP_PRIVATE
  return p < 0 ? nullptr : (void *)p;
}
static Str mapManifest(Handle fd, usize &size) {
  long n = trap(199, fd, 0, 2); // lseek(..., SEEK_END)
  if (n <= 0)
    return nullptr;
  size = usize(n);
  long p = trap(197, 0, n, 1, 2, fd); // PROT_READ, MAP_PRIVATE
  return p < 0 ? nullptr : (Str)p;
}
[[noreturn]] static void finish(int status) {
  trap(1, status);
  __builtin_unreachable();
}
static Handle openFile(const char *p, bool out) {
  return int(trap(5, long(p), out ? 0x201 : 0, 0755));
}
static long transfer(int fd, void *p, usize n, bool out) {
  long r;
  do {
    r = trap(out ? 4 : 3, fd, long(p), n);
  } while (r == -4);
  return r;
}
static void closeFile(int fd) { trap(6, fd); }
static bool exists(const char *p) { return trap(33, long(p), 0) == 0; }
static bool cwd(char *p, usize n) {
  if (n < 1024)
    return false; // F_GETPATH requires MAXPATHLEN
  int fd = openFile(".", false);
  if (fd < 0)
    fail("cannot open current directory");
  long r = trap(92, fd, 50, long(p));
  closeFile(fd);
  if (r < 0)
    fail("F_GETPATH failed");
  return true;
}
static int execute(const char *file, const char **args, const char **env) {
  return int(-trap(59, long(file), long(args), long(env)));
}
