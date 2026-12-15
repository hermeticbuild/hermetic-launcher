// Win32 declarations for the two supported 64-bit ABIs. No CRT or C++ runtime.
#pragma once
using Handle = long long;
using Wide = const wchar_t *;
using Dword = unsigned long;
struct Startup {
  Dword size;
  wchar_t *reserved, *desktop, *title;
  Dword x, y, width, height, cols, rows, fill, flags;
  unsigned short show, cb;
  byte *bytes;
  Handle input, output, error;
};
struct Child {
  Handle process, thread;
  Dword pid, tid;
};
struct JobLimits {
  long long processTime, jobTime;
  Dword flags;
  usize minimum, maximum;
  Dword active;
  usize affinity;
  Dword priority, scheduling;
  long long counters[6];
  usize limits[4];
};
#define API extern "C" __declspec(dllimport)
API void *VirtualAlloc(void *, usize, Dword, Dword);
API void ExitProcess(uint);
API Handle GetStdHandle(Dword);
API int ReadFile(Handle, void *, Dword, Dword *, void *);
API int WriteFile(Handle, const void *, Dword, Dword *, void *);
API Handle CreateFileW(Wide, Dword, Dword, void *, Dword, Dword, Handle);
API Dword GetFileAttributesW(Wide);
API int CloseHandle(Handle);
API int MultiByteToWideChar(uint, Dword, Str, int, wchar_t *, int);
API int WideCharToMultiByte(uint, Dword, Wide, int, char *, int, Str, int *);
API wchar_t *GetCommandLineW();
API wchar_t *GetEnvironmentStringsW();
API Dword GetModuleFileNameW(Handle, wchar_t *, Dword);
API Dword GetFinalPathNameByHandleW(Handle, wchar_t *, Dword, Dword);
API int CreateProcessW(Wide, wchar_t *, void *, void *, int, Dword, void *,
                       Wide, Startup *, Child *);
API Handle CreateJobObjectW(void *, Wide);
API int SetInformationJobObject(Handle, int, void *, Dword);
API int AssignProcessToJobObject(Handle, Handle);
API Dword ResumeThread(Handle);
API Dword WaitForSingleObject(Handle, Dword);
API int GetExitCodeProcess(Handle, Dword *);
API int TerminateProcess(Handle, uint);
API wchar_t **CommandLineToArgvW(Wide, int *);
#undef API
static void *allocate(usize n) { return VirtualAlloc(nullptr, n, 0x3000, 4); }
[[noreturn]] static void finish(int n) {
  ExitProcess(n);
  for (;;) {
  }
}
static long transfer(Handle fd, void *p, usize n, bool out) {
  if (fd == 1 || fd == 2)
    fd = GetStdHandle(fd == 1 ? -11 : -12);
  Dword size;
  int ok = out ? WriteFile(fd, p, Dword(n), &size, nullptr)
               : ReadFile(fd, p, Dword(n), &size, nullptr);
  return ok ? long(size) : -1;
}
static void closeFile(Handle fd) { CloseHandle(fd); }
static Handle openFile(Str, bool);
static bool exists(Str);
