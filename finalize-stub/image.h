#pragma once
#include "sha256.h"
#include "templates.h" // Generated from the exact 16 input images, before compiling the host tool.

static void require(bool condition) {
  if (!condition)
    fail("invalid or mismatched launcher template, expected " HL_VERSION);
}
static usize aligned(usize n, usize unit) {
  require(unit && !(unit & (unit - 1)));
  return add(n, unit - 1) & ~(unit - 1);
}
// Read fields explicitly so a 32-bit or big-endian host can finalize any
// target.
struct Image {
  Arena &mem;
  Buffer file;
  bool big = false;
  byte *at(usize off, usize n = 1) {
    require(off <= file.size && n <= file.size - off);
    return (byte *)file.data + off;
  }
  usize get(usize off, int bytes = 4) {
    byte *p = at(off, bytes);
    usize x = 0;
    for (int i = 0; i < bytes; i++) {
      require(x <= (~usize(0) >> 8));
      x = x * 256 + p[big ? i : bytes - 1 - i];
    }
    return x;
  }
  void put(usize off, usize value, int bytes = 4) {
    byte *p = at(off, bytes);
    for (int i = 0; i < bytes; i++) {
      p[big ? bytes - 1 - i : i] = byte(value);
      value >>= 8;
    }
    require(!value);
  }
  void resize(usize n) {
    file.reserve(mem, n);
    if (n > file.size)
      memset(file.data + file.size, 0, n - file.size);
    file.size = n;
  }
  void elf(usize pos, usize size) {
    big = *at(5) == 2;
    bool wide = *at(4) == 2;
    int word = wide ? 8 : 4;
    usize ph = get(wide ? 32 : 28, word);
    int step = wide ? 56 : 32;
    usize count = get(wide ? 56 : 44, 2);
    for (usize i = 0; i < count; i++, ph += step) {
      if (get(ph) != 1 || get(ph + (wide ? 8 : 4), word) != pos)
        continue;
      require(get(ph + (wide ? 4 : 24)) == 4);
      put(ph + (wide ? 32 : 16), size, word);
      put(ph + (wide ? 40 : 20), size, word);
      // Section tables are optional and would be overwritten by the payload.
      put(wide ? 40 : 32, 0, word);
      put(wide ? 58 : 46, 0, 6);
      resize(add(pos, size));
      return;
    }
    require(false);
  }
  void pe(usize pos, usize size) {
    usize header = get(60);
    require(get(header) == 0x4550);
    usize opt = header + 24;
    usize section = opt + get(header + 20, 2) + (get(header + 6, 2) - 1) * 40;
    require(get(section + 20) == pos && get(section + 36) == 0x40000040);
    usize raw = aligned(size, get(opt + 36));
    put(opt + 8, add(get(opt + 8) - get(section + 16), raw));
    put(section + 8, size);
    put(section + 16, raw);
    put(opt + 56, aligned(add(get(section + 12), size), get(opt + 32)));
    resize(add(pos, raw));
  }
  void shift(usize field, usize delta) {
    if (get(field))
      put(field, add(get(field), delta));
  }
  void macho(usize pos, usize size, const Buffer &config) {
    usize cmd = 32, configSeg = 0, link = 0, sig = 0;
    for (usize i = 0; i < get(16); ++i, cmd += get(cmd + 4)) {
      if (get(cmd) == 0x19) {
        Str name = (Str)at(cmd + 8, 16);
        if (equal(name, "__TEXT"))
          configSeg = cmd;
        if (equal(name, "__LINKEDIT"))
          link = cmd;
      }
      if (get(cmd) == 0x1d)
        sig = cmd;
    }
    require(configSeg && link && sig);
    // Both templates put the immutable payload last in __TEXT. Reuse
    // page padding before moving __LINKEDIT, including on 16 KiB systems.
    usize section = configSeg + 72 + 80 * (get(configSeg + 64) - 1);
    require(equal((Str)at(section, 16), "__config") &&
            get(section + 48) == pos);
    usize unit = get(4) == 0x100000c ? 16384 : 4096;
    usize old = get(link + 40, 8);
    usize start = get(configSeg + 40, 8);
    usize span = aligned(add(pos - start, size), unit);
    require(start + span >= old);
    usize delta = start + span - old;
    put(section + 40, size, 8);
    put(configSeg + 32, span, 8);
    put(configSeg + 48, span, 8);
    put(link + 40, old + delta, 8);
    // The VM base is 4 GiB even when the host is 32-bit.
    shift(link + 24, delta);
    cmd = 32;
    for (usize i = 0; i < get(16); ++i, cmd += get(cmd + 4)) {
      switch (get(cmd)) {
      case 0x2:
        shift(cmd + 8, delta);
        shift(cmd + 16, delta);
        break;
      case 0xb:
        for (int j = 32; j <= 72; j += 8)
          shift(cmd + j, delta);
        break;
      case 0x80000034:
      case 0x80000033:
      case 0x29:
      case 0x1d:
        shift(cmd + 8, delta);
        break;
      }
    }
    usize signature = get(sig + 8);
    // Keep lld's signing identifier and flags. The signed executable
    // segment grows with __TEXT, followed by one hash per 4 KiB page.
    usize oldSig = signature - delta;
    require(be32(at(oldSig, 20)) == 0xfade0cc0 && be32(at(oldSig + 8, 4)) == 1);
    uint offset = be32(at(oldSig + 16, 4));
    byte *cd = at(oldSig + offset, 88);
    require(be32(cd) == 0xfade0c02 && cd[36] == 32 && cd[37] == 2 &&
            cd[39] == 12);
    // Version 0x20400 and later describe the extent of executable pages.
    require(be32(cd + 8) >= 0x20400 && be32(cd + 4) >= 88);
    putBE(cd + 76, uint(span));
    usize hashes = be32(cd + 16);
    usize pages = aligned(signature, 4096) / 4096;
    usize sigsize = add(offset + hashes, pages * 32);
    usize length = add(signature, sigsize);
    put(sig + 12, sigsize);
    put(link + 32, length - start - span, 8);
    put(link + 48, length - start - span, 8);
    Buffer tail;
    tail.push(mem, at(old), oldSig - old + offset + hashes);
    resize(length);
    memcpy(at(old + delta, tail.size), tail.data, tail.size);
    memcpy(at(pos + 32, config.size), config.data, config.size);
    sign(signature, sigsize);
  }
  void sign(usize signature, usize sigsize) {
    byte *blob = at(signature, sigsize);
    usize offset = be32(blob + 16);
    byte *cd = blob + offset;
    usize hashes = be32(cd + 16);
    usize pages = aligned(signature, 4096) / 4096;
    putBE(blob + 4, uint(sigsize));
    putBE(cd + 4, uint(sigsize - offset));
    putBE(cd + 28, uint(pages));
    putBE(cd + 32, uint(signature));
    for (usize i = 0; i < pages; ++i) {
      usize n = signature - i * 4096;
      sha256(at(i * 4096), n > 4096 ? 4096 : n, cd + hashes + i * 32);
    }
  }
  void patch(const Buffer &config, bool needsLarge, usize argc, usize envc) {
    byte digest[32];
    sha256(at(0), file.size, digest);
    bool matched = false;
    for (const auto &expected : templates) {
      int i = 0;
      while (i < 32 && expected[i] == digest[i])
        ++i;
      if (i == 32) {
        matched = true;
        break;
      }
    }
    require(matched);
    usize pos = 0;
    for (usize i = 0; i + 32 <= file.size; ++i) {
      if (prefix(file.data + i, "HERMETIC-LAUNCHER-CPP-02:")) {
        require(!pos);
        pos = i;
      }
    }
    require(pos && !*at(pos + 26));
    bool large = *at(pos + 25) == 'L';
    if (!large && needsLarge)
      fail("configuration requires the larger stub");
    usize size = add(32, config.size);
    *at(pos + 26) = '!';
    uint magic = uint(get(0));
    // Reuse the template marker for the exact pointer counts. Store each
    // in a separate eight-byte slot using the target ABI, before signing.
    bool isElf = magic == 0x464c457f;
    big = isElf && *at(5) == 2;
    int width = isElf && *at(4) == 1 ? 4 : 8;
    put(pos, argc, width);
    put(pos + 8, envc, width);
    big = false;
    if (magic == 0xfeedfacf)
      return macho(pos, size, config);
    if (isElf)
      elf(pos, size);
    else if (get(0, 2) == 0x5a4d)
      pe(pos, size);
    else
      require(false);
    memcpy(at(pos + 32, config.size), config.data, config.size);
  }
};
