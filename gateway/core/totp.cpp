#include "totp.hpp"

#include <cstring>

namespace gw {

namespace {

uint32_t rol(uint32_t x, int n) { return (x << n) | (x >> (32 - n)); }

std::string sha1(const std::string& data) {
    uint32_t h[5] = {0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0};
    std::string m = data;
    const uint64_t bits = static_cast<uint64_t>(data.size()) * 8;
    m += static_cast<char>(0x80);
    while (m.size() % 64 != 56) m += '\0';
    for (int i = 7; i >= 0; --i) m += static_cast<char>((bits >> (i * 8)) & 0xff);
    for (size_t off = 0; off < m.size(); off += 64) {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            const auto* p = reinterpret_cast<const unsigned char*>(m.data() + off + i * 4);
            w[i] = (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | p[3];
        }
        for (int i = 16; i < 80; ++i) w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
        for (int i = 0; i < 80; ++i) {
            uint32_t f, k;
            if (i < 20) f = (b & c) | (~b & d), k = 0x5A827999;
            else if (i < 40) f = b ^ c ^ d, k = 0x6ED9EBA1;
            else if (i < 60) f = (b & c) | (b & d) | (c & d), k = 0x8F1BBCDC;
            else f = b ^ c ^ d, k = 0xCA62C1D6;
            const uint32_t t = rol(a, 5) + f + e + k + w[i];
            e = d, d = c, c = rol(b, 30), b = a, a = t;
        }
        h[0] += a, h[1] += b, h[2] += c, h[3] += d, h[4] += e;
    }
    std::string out;
    for (uint32_t v : h)
        for (int i = 3; i >= 0; --i) out += static_cast<char>((v >> (i * 8)) & 0xff);
    return out;
}

const char kB32[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

}  // namespace

std::string hmac_sha1(const std::string& key, const std::string& msg) {
    std::string k = key.size() > 64 ? sha1(key) : key;
    k.resize(64, '\0');
    std::string ipad(64, '\0'), opad(64, '\0');
    for (int i = 0; i < 64; ++i) {
        ipad[i] = static_cast<char>(k[i] ^ 0x36);
        opad[i] = static_cast<char>(k[i] ^ 0x5c);
    }
    return sha1(opad + sha1(ipad + msg));
}

std::string base32_encode(const std::string& bytes) {
    std::string out;
    uint32_t buf = 0;
    int n = 0;
    for (unsigned char c : bytes) {
        buf = (buf << 8) | c;
        n += 8;
        while (n >= 5) {
            out += kB32[(buf >> (n - 5)) & 31];
            n -= 5;
        }
    }
    if (n > 0) out += kB32[(buf << (5 - n)) & 31];
    return out;
}

bool base32_decode(const std::string& text, std::string& out) {
    out.clear();
    uint32_t buf = 0;
    int n = 0;
    for (char ch : text) {
        if (ch == ' ' || ch == '=' || ch == '-') continue;
        const char u = (ch >= 'a' && ch <= 'z') ? static_cast<char>(ch - 32) : ch;
        const char* p = std::strchr(kB32, u);
        if (!p || !*p) return false;
        buf = (buf << 5) | static_cast<uint32_t>(p - kB32);
        n += 5;
        if (n >= 8) {
            out += static_cast<char>((buf >> (n - 8)) & 0xff);
            n -= 8;
        }
    }
    return !out.empty();
}

std::string totp_code(const std::string& key, uint64_t unix_s, int digits, int step_s) {
    const uint64_t counter = unix_s / static_cast<uint64_t>(step_s);
    std::string msg(8, '\0');
    for (int i = 7; i >= 0; --i) msg[7 - i] = static_cast<char>((counter >> (i * 8)) & 0xff);
    const std::string h = hmac_sha1(key, msg);
    const int off = h[19] & 0x0f;
    const uint32_t bin = (uint32_t(h[off] & 0x7f) << 24) | (uint32_t(uint8_t(h[off + 1])) << 16) |
                         (uint32_t(uint8_t(h[off + 2])) << 8) | uint8_t(h[off + 3]);
    uint32_t mod = 1;
    for (int i = 0; i < digits; ++i) mod *= 10;
    std::string s = std::to_string(bin % mod);
    return std::string(static_cast<size_t>(digits) - s.size(), '0') + s;
}

bool totp_check(const std::string& key, const std::string& code, uint64_t unix_s, uint64_t& last_step) {
    if (code.size() != 6) return false;
    const uint64_t now_step = unix_s / 30;
    bool hit = false;
    uint64_t step = 0;
    for (int d = -1; d <= 1; ++d) {  // 같은 시간 비교처럼 세 칸 모두 본다
        const uint64_t s = now_step + d;
        const std::string want = totp_code(key, s * 30);
        unsigned diff = 0;
        for (size_t i = 0; i < 6; ++i) diff |= static_cast<unsigned>(want[i] ^ code[i]);
        if (diff == 0 && !hit) {
            hit = true;
            step = s;
        }
    }
    if (!hit || step <= last_step) return false;  // 이미 쓴 칸(같은 코드 다시) 거절
    last_step = step;
    return true;
}

std::string totp_uri(const std::string& issuer, const std::string& user, const std::string& secret_b32) {
    return "otpauth://totp/" + issuer + ":" + user + "?secret=" + secret_b32 + "&issuer=" + issuer + "&algorithm=SHA1&digits=6&period=30";
}

}  // namespace gw
