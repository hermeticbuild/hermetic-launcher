#define HL_RUNFILES 1
#define HL_LOOKUP 1
#define HL_IDENTITY 1
#define HL_EXPORT 1
#define HL_SEARCH HL_LARGE
#define HL_TEMPLATES HL_LARGE
#define HL_ENV HL_LARGE
#define HL_ENV_EXTEND HL_LARGE

#include "base.h"

// Only the finalizer knows the layout of the surrounding executable.
// The linker places this section last so either stub can grow in place.
#ifdef _WIN32
#pragma section(".hlcfg", read)
#define REGION __declspec(allocate(".hlcfg"))
#elif defined(__APPLE__)
#define REGION __attribute__((section("__TEXT,__config"), used))
#else
#define REGION __attribute__((section(".hlcfg"), used))
#endif

REGION extern const char region[33] =
#if HL_LARGE
    "HERMETIC-LAUNCHER-CPP-02:L";
#else
    "HERMETIC-LAUNCHER-CPP-02:M";
#endif
static Str payload() {
  // Read from the mapped image even under whole-program optimization.
  auto data = (const volatile char *)region;
  if (data[26] != '!')
    fail("This is a template stub runner. Finalize before use.");
  Str volatile address = region + 32;
  return address;
}
// Native-sized counts live in two eight-byte slots inside the marker.
// Read them as bytes so even unaligned configurations are safe.
static usize payloadCount(Str slot) {
  usize count;
  memcpy(&count, slot, sizeof(count));
  return count;
}
#include "launcher.h"
