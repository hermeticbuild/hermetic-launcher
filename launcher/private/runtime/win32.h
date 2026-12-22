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
API int GetFileInformationByHandle(Handle, Dword *);
API int SetEndOfFile(Handle);
API int GetFileSizeEx(Handle, long long *);
API Handle CreateFileMappingW(Handle, void *, Dword, Dword, Dword, Wide);
API void *MapViewOfFile(Handle, Dword, Dword, Dword, usize);
API int CloseHandle(Handle);
API int MultiByteToWideChar(uint, Dword, Str, int, wchar_t *, int);
API int WideCharToMultiByte(uint, Dword, Wide, int, char *, int, Str, int *);
API wchar_t *GetCommandLineW();
API wchar_t *GetEnvironmentStringsW();
API Dword GetModuleFileNameW(Handle, wchar_t *, Dword);
API Dword GetFullPathNameW(Wide, Dword, wchar_t *, wchar_t **);
API Dword GetFinalPathNameByHandleW(Handle, wchar_t *, Dword, Dword);
API int CreateProcessW(Wide, wchar_t *, void *, void *, int, Dword, void *,
                       Wide, Startup *, Child *);
API int SetConsoleCtrlHandler(int (*)(Dword), int);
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
static Str mapManifest(Handle fd, usize &size) {
  long long n;
  if (!GetFileSizeEx(fd, &n) || n <= 0)
    return nullptr;
  size = usize(n);
  Handle mapping = CreateFileMappingW(fd, nullptr, 2, 0, 0, nullptr);
  if (!mapping)
    return nullptr;
  Str data = (Str)MapViewOfFile(mapping, 4, 0, 0, size);
  CloseHandle(mapping);
  return data;
}
static Handle openFile(Str, bool);
static bool exists(Str, bool allowDirectory = true);
