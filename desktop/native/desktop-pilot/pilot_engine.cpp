// Maimi Desktop Pilot Engine (Win32 C++20, zero third-party deps, asInvoker)
// Text-driven, MiniSkydive-inspired local desktop automation engine:
// - Fast Windows UI Automation (IUIAutomation) tree inspection (~15-30ms)
// - Window-scoped whitelist (max 3 bound windows; rejects unbound targets)
// - In-memory only PrintWindow screenshot (zero disk writes, optional SoM labels)
// - Local window picker and timed task scope. Partial action batches cannot roll back.
// - Hard password-field block (IsPassword == VARIANT_TRUE)
// - Click-through layered emerald highlight + virtual cursor + status pill overlay
// - Real-time low-level hooks (WH_KEYBOARD_LL + WH_MOUSE_LL): double-Esc or physical
//   mouse/keyboard movement instantaneously aborts & yields control back to user.

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN

#include <windows.h>
#include <objbase.h>
#include <oleauto.h>
#include <uiautomation.h>
#include <dwmapi.h>
#include <psapi.h>
#include <gdiplus.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <future>
#include <iostream>
#include <map>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include "json_min.hpp"

#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "gdiplus.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "oleaut32.lib")
#pragma comment(lib, "uiautomationcore.lib")
#pragma comment(lib, "dwmapi.lib")
#pragma comment(lib, "psapi.lib")

namespace {

// ---------------------------------------------------------------------------
// UTF-8 <-> UTF-16 & Base64 helpers
// ---------------------------------------------------------------------------
std::string to_utf8(const std::wstring& ws) {
    if (ws.empty()) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()), nullptr, 0, nullptr, nullptr);
    if (n <= 0) return {};
    std::string out(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()), out.data(), n, nullptr, nullptr);
    return out;
}

std::wstring to_wide(const std::string& s) {
    if (s.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (n <= 0) return {};
    std::wstring out(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), n);
    return out;
}

std::string to_lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

std::string hwnd_to_hex(HWND h) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "0x%llx", static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(h)));
    return buf;
}

HWND hex_to_hwnd(const std::string& s) {
    if (s.empty()) return nullptr;
    try {
        unsigned long long v = std::stoull(s, nullptr, 0);
        return reinterpret_cast<HWND>(static_cast<uintptr_t>(v));
    } catch (...) {
        return nullptr;
    }
}

std::string base64_encode(const uint8_t* data, size_t len) {
    static const char* kTbl = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((len + 2) / 3) * 4);
    for (size_t i = 0; i < len; i += 3) {
        uint32_t n = static_cast<uint32_t>(data[i]) << 16;
        if (i + 1 < len) n |= static_cast<uint32_t>(data[i + 1]) << 8;
        if (i + 2 < len) n |= static_cast<uint32_t>(data[i + 2]);
        out.push_back(kTbl[(n >> 18) & 63]);
        out.push_back(kTbl[(n >> 12) & 63]);
        out.push_back((i + 1 < len) ? kTbl[(n >> 6) & 63] : '=');
        out.push_back((i + 2 < len) ? kTbl[n & 63] : '=');
    }
    return out;
}

std::string process_basename(DWORD pid) {
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) return "";
    wchar_t buf[MAX_PATH * 2] = {};
    DWORD sz = static_cast<DWORD>(std::size(buf));
    std::string name;
    if (QueryFullProcessImageNameW(h, 0, buf, &sz)) {
        std::wstring full(buf, sz);
        size_t pos = full.find_last_of(L"\\/");
        name = to_utf8(pos == std::wstring::npos ? full : full.substr(pos + 1));
    }
    CloseHandle(h);
    return name;
}

bool is_sensitive_process(const std::string& proc) {
    std::string p = to_lower_ascii(proc);
    static const char* kBlocked[] = {
        "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe",
        "enpass.exe", "lastpass.exe", "dashlane.exe", "roboform.exe",
        "nordpass.exe", "credentialuibroker.exe", "consent.exe",
        "logonui.exe", "lockapp.exe", "lsass.exe", "mmc.exe",
        "regedit.exe", "taskmgr.exe"
    };
    for (const char* b : kBlocked) {
        if (p == b) return true;
    }
    return false;
}

bool is_token_elevated_or_high_il(HANDLE tok) {
    TOKEN_ELEVATION elev{};
    DWORD cb = 0;
    if (GetTokenInformation(tok, TokenElevation, &elev, sizeof(elev), &cb) && elev.TokenIsElevated) {
        return true;
    }
    DWORD ilLen = 0;
    GetTokenInformation(tok, TokenIntegrityLevel, nullptr, 0, &ilLen);
    if (ilLen > 0) {
        std::vector<uint8_t> buf(ilLen);
        if (GetTokenInformation(tok, TokenIntegrityLevel, buf.data(), ilLen, &ilLen)) {
            auto* tml = reinterpret_cast<TOKEN_MANDATORY_LABEL*>(buf.data());
            if (tml->Label.Sid) {
                UCHAR count = *GetSidSubAuthorityCount(tml->Label.Sid);
                if (count > 0) {
                    DWORD rid = *GetSidSubAuthority(tml->Label.Sid, static_cast<DWORD>(count - 1));
                    if (rid >= SECURITY_MANDATORY_HIGH_RID) return true;
                }
            }
        }
    }
    return false;
}

bool is_current_process_elevated() {
    static const bool kSelfElevated = []() {
        HANDLE tok = nullptr;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &tok) || !tok) return false;
        bool elevated = is_token_elevated_or_high_il(tok);
        CloseHandle(tok);
        return elevated;
    }();
    return kSelfElevated;
}

bool is_uipi_blocked_process(DWORD pid) {
    if (!pid || pid == GetCurrentProcessId()) return false;
    if (is_current_process_elevated()) return false;
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) {
        return GetLastError() == ERROR_ACCESS_DENIED;
    }
    HANDLE tok = nullptr;
    bool blocked = false;
    if (OpenProcessToken(h, TOKEN_QUERY, &tok) && tok) {
        blocked = is_token_elevated_or_high_il(tok);
        CloseHandle(tok);
    } else if (GetLastError() == ERROR_ACCESS_DENIED) {
        blocked = true;
    }
    CloseHandle(h);
    return blocked;
}

// ---------------------------------------------------------------------------
// Global State: Overlay, Low-Level Interruption Hooks, Whitelist, UIA Cache
// ---------------------------------------------------------------------------
constexpr UINT WM_APP_REDRAW = WM_APP + 101;
constexpr UINT WM_APP_SHUTDOWN = WM_APP + 102;
constexpr UINT_PTR TIMER_AUTOCLEAR = 1;

struct OverlayBox {
    RECT rect{0, 0, 0, 0};
    std::wstring label;
    bool active = false;
};

struct OverlayState {
    bool show_banner = false;
    std::wstring banner_text;
    OverlayBox box;
    bool show_cursor = false;
    POINT cursor_pos{0, 0};
    ULONGLONG auto_clear_at = 0;
};

std::mutex g_overlay_mu;
OverlayState g_overlay;
std::atomic<HWND> g_overlay_hwnd{nullptr};
std::atomic<DWORD> g_overlay_thread_id{0};
std::atomic<DWORD> g_hook_thread_id{0};
std::atomic<HHOOK> g_kb_hook{nullptr};
std::atomic<HHOOK> g_mouse_hook{nullptr};
std::atomic<bool> g_input_blocked{false};

std::atomic<bool> g_executing_batch{false};
std::atomic<bool> g_interrupted{false};
std::mutex g_interrupt_mu;
std::string g_interrupt_reason;
std::atomic<ULONGLONG> g_last_esc_ms{0};
std::atomic<int> g_human_anchor_x{0};
std::atomic<int> g_human_anchor_y{0};
std::atomic<bool> g_human_anchor_set{false};

void trigger_interrupt(const std::string& reason) {
    bool expected = false;
    if (g_interrupted.compare_exchange_strong(expected, true)) {
        std::lock_guard<std::mutex> lk(g_interrupt_mu);
        g_interrupt_reason = reason;
        if (HWND ov = g_overlay_hwnd.load()) PostMessageW(ov, WM_APP_REDRAW, 0, 0);
    }
}

void clear_interrupt() {
    g_interrupted.store(false);
    std::lock_guard<std::mutex> lk(g_interrupt_mu);
    g_interrupt_reason.clear();
}

std::string get_interrupt_reason() {
    std::lock_guard<std::mutex> lk(g_interrupt_mu);
    return g_interrupt_reason;
}

LRESULT CALLBACK LowLevelKeyboardProc(int nCode, WPARAM wParam, LPARAM lParam) {
    if (nCode == HC_ACTION) {
        auto* p = reinterpret_cast<KBDLLHOOKSTRUCT*>(lParam);
        const bool injected = (p->flags & LLKHF_INJECTED) != 0;
        if (!injected && (wParam == WM_KEYDOWN || wParam == WM_SYSKEYDOWN)) {
            if (p->vkCode == VK_ESCAPE) {
                ULONGLONG now = GetTickCount64();
                ULONGLONG prev = g_last_esc_ms.exchange(now);
                if (now - prev <= 550) {
                    trigger_interrupt("DOUBLE_ESC");
                    if (HWND ov = g_overlay_hwnd.load()) PostMessageW(ov, WM_APP_REDRAW, 0, 0);
                } else if (g_executing_batch.load()) {
                    // Single Esc while executing also immediately stops batch
                    trigger_interrupt("ESC_PRESSED");
                }
            } else if (g_executing_batch.load()) {
                trigger_interrupt("HUMAN_KEYBOARD_TAKEOVER");
            }
        }
    }
    return CallNextHookEx(g_kb_hook.load(), nCode, wParam, lParam);
}

LRESULT CALLBACK LowLevelMouseProc(int nCode, WPARAM wParam, LPARAM lParam) {
    if (nCode == HC_ACTION && g_executing_batch.load()) {
        auto* p = reinterpret_cast<MSLLHOOKSTRUCT*>(lParam);
        const bool injected = (p->flags & LLMHF_INJECTED) != 0;
        if (!injected) {
            if (wParam == WM_LBUTTONDOWN || wParam == WM_RBUTTONDOWN || wParam == WM_MBUTTONDOWN) {
                trigger_interrupt("HUMAN_MOUSE_CLICK");
            } else if (wParam == WM_MOUSEMOVE) {
                if (!g_human_anchor_set.load()) {
                    g_human_anchor_x.store(p->pt.x);
                    g_human_anchor_y.store(p->pt.y);
                    g_human_anchor_set.store(true);
                } else {
                    int dx = p->pt.x - g_human_anchor_x.load();
                    int dy = p->pt.y - g_human_anchor_y.load();
                    if (dx * dx + dy * dy > 28 * 28) {
                        trigger_interrupt("HUMAN_MOUSE_MOVE");
                    }
                }
            }
        }
    }
    return CallNextHookEx(g_mouse_hook.load(), nCode, wParam, lParam);
}

void render_overlay(HWND hwnd) {
    OverlayState st;
    {
        std::lock_guard<std::mutex> lk(g_overlay_mu);
        if (g_overlay.auto_clear_at && GetTickCount64() >= g_overlay.auto_clear_at) {
            g_overlay.box.active = false;
            g_overlay.show_cursor = false;
            g_overlay.auto_clear_at = 0;
        }
        st = g_overlay;
    }
    if (g_interrupted.load()) {
        st.box.active = false;
        st.show_cursor = false;
        st.show_banner = false;
    }

    int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
    int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
    int vw = std::max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
    int vh = std::max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));

    bool anything = st.show_banner || st.box.active || st.show_cursor;
    if (!anything) {
        ShowWindow(hwnd, SW_HIDE);
        return;
    }

    HDC screenDC = GetDC(nullptr);
    HDC memDC = CreateCompatibleDC(screenDC);
    BITMAPINFO bmi{};
    bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bmi.bmiHeader.biWidth = vw;
    bmi.bmiHeader.biHeight = -vh;
    bmi.bmiHeader.biPlanes = 1;
    bmi.bmiHeader.biBitCount = 32;
    bmi.bmiHeader.biCompression = BI_RGB;

    void* bits = nullptr;
    HBITMAP bmp = CreateDIBSection(screenDC, &bmi, DIB_RGB_COLORS, &bits, nullptr, 0);
    HGDIOBJ oldBmp = SelectObject(memDC, bmp);
    if (bits) std::memset(bits, 0, static_cast<size_t>(vw) * static_cast<size_t>(vh) * 4);

    if (bits) {
        Gdiplus::Bitmap layerBmp(vw, vh, vw * 4, PixelFormat32bppPARGB, static_cast<BYTE*>(bits));
        Gdiplus::Graphics g(&layerBmp);
        g.SetSmoothingMode(Gdiplus::SmoothingModeAntiAlias);
        g.SetTextRenderingHint(Gdiplus::TextRenderingHintAntiAliasGridFit);

        // 1. Highlight box around target element (MEGMEET emerald glow)
        if (st.box.active) {
            Gdiplus::REAL x = static_cast<Gdiplus::REAL>(st.box.rect.left - vx);
            Gdiplus::REAL y = static_cast<Gdiplus::REAL>(st.box.rect.top - vy);
            Gdiplus::REAL w = static_cast<Gdiplus::REAL>(std::max<LONG>(4, st.box.rect.right - st.box.rect.left));
            Gdiplus::REAL h = static_cast<Gdiplus::REAL>(std::max<LONG>(4, st.box.rect.bottom - st.box.rect.top));

            Gdiplus::SolidBrush fill(Gdiplus::Color(42, 16, 185, 129));
            Gdiplus::Pen outerGlow(Gdiplus::Color(110, 52, 211, 153), 6.0f);
            Gdiplus::Pen border(Gdiplus::Color(245, 16, 185, 129), 2.5f);
            g.FillRectangle(&fill, x, y, w, h);
            g.DrawRectangle(&outerGlow, x, y, w, h);
            g.DrawRectangle(&border, x, y, w, h);

            if (!st.box.label.empty()) {
                Gdiplus::FontFamily ff(L"Microsoft YaHei UI");
                Gdiplus::Font font(&ff, 12.5f, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
                Gdiplus::RectF layout(0, 0, 420, 40), bounds;
                g.MeasureString(st.box.label.c_str(), -1, &font, layout, &bounds);
                Gdiplus::REAL pw = bounds.Width + 18.0f;
                Gdiplus::REAL ph = bounds.Height + 10.0f;
                Gdiplus::REAL px = std::clamp(x, 8.0f, std::max(8.0f, static_cast<Gdiplus::REAL>(vw) - pw - 8.0f));
                Gdiplus::REAL py = (y >= ph + 6.0f) ? (y - ph - 4.0f) : (y + h + 4.0f);

                Gdiplus::SolidBrush pillBg(Gdiplus::Color(235, 7, 17, 14));
                Gdiplus::Pen pillEdge(Gdiplus::Color(235, 52, 211, 153), 1.5f);
                Gdiplus::SolidBrush pillFg(Gdiplus::Color(255, 237, 249, 243));
                g.FillRectangle(&pillBg, px, py, pw, ph);
                g.DrawRectangle(&pillEdge, px, py, pw, ph);
                g.DrawString(st.box.label.c_str(), -1, &font, Gdiplus::PointF(px + 9.0f, py + 5.0f), &pillFg);
            }
        }

        // 2. Virtual AI Cursor marker
        if (st.show_cursor) {
            Gdiplus::REAL cx = static_cast<Gdiplus::REAL>(st.cursor_pos.x - vx);
            Gdiplus::REAL cy = static_cast<Gdiplus::REAL>(st.cursor_pos.y - vy);
            Gdiplus::SolidBrush halo(Gdiplus::Color(70, 52, 211, 153));
            Gdiplus::Pen ring(Gdiplus::Color(245, 52, 211, 153), 2.5f);
            Gdiplus::SolidBrush dot(Gdiplus::Color(255, 255, 255, 255));
            g.FillEllipse(&halo, cx - 16.0f, cy - 16.0f, 32.0f, 32.0f);
            g.DrawEllipse(&ring, cx - 11.0f, cy - 11.0f, 22.0f, 22.0f);
            g.FillEllipse(&dot, cx - 3.0f, cy - 3.0f, 6.0f, 6.0f);
        }

        // 3. Top-center non-intrusive status & emergency-stop pill
        if (st.show_banner) {
            std::wstring text = st.banner_text.empty()
                ? L"麦米桌面操控中 · 连按两次 Esc 或移动鼠标立即接管"
                : st.banner_text;
            Gdiplus::FontFamily ff(L"Microsoft YaHei UI");
            Gdiplus::Font font(&ff, 13.0f, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            Gdiplus::RectF layout(0, 0, 760, 48), bounds;
            g.MeasureString(text.c_str(), -1, &font, layout, &bounds);
            Gdiplus::REAL pw = bounds.Width + 36.0f;
            Gdiplus::REAL ph = bounds.Height + 14.0f;
            int primW = GetSystemMetrics(SM_CXSCREEN);
            Gdiplus::REAL px = static_cast<Gdiplus::REAL>(-vx) + (primW - pw) / 2.0f;
            Gdiplus::REAL py = static_cast<Gdiplus::REAL>(-vy) + 14.0f;

            Gdiplus::SolidBrush bg(Gdiplus::Color(232, 7, 17, 14));
            Gdiplus::Pen border(Gdiplus::Color(240, 52, 211, 153), 1.8f);
            Gdiplus::SolidBrush dot(Gdiplus::Color(255, 52, 211, 153));
            Gdiplus::SolidBrush fg(Gdiplus::Color(255, 237, 249, 243));
            g.FillRectangle(&bg, px, py, pw, ph);
            g.DrawRectangle(&border, px, py, pw, ph);
            g.FillEllipse(&dot, px + 11.0f, py + ph / 2.0f - 4.0f, 8.0f, 8.0f);
            g.DrawString(text.c_str(), -1, &font, Gdiplus::PointF(px + 25.0f, py + 7.0f), &fg);
        }
    }

    POINT ptSrc{0, 0};
    POINT ptDst{vx, vy};
    SIZE szWnd{vw, vh};
    BLENDFUNCTION bf{};
    bf.BlendOp = AC_SRC_OVER;
    bf.SourceConstantAlpha = 255;
    bf.AlphaFormat = AC_SRC_ALPHA;

    ShowWindow(hwnd, SW_SHOWNOACTIVATE);
    UpdateLayeredWindow(hwnd, screenDC, &ptDst, &szWnd, memDC, &ptSrc, 0, &bf, ULW_ALPHA);

    SelectObject(memDC, oldBmp);
    DeleteObject(bmp);
    DeleteDC(memDC);
    ReleaseDC(nullptr, screenDC);
}

LRESULT CALLBACK OverlayWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
        case WM_APP_REDRAW:
            render_overlay(hwnd);
            return 0;
        case WM_TIMER:
            if (wp == TIMER_AUTOCLEAR) {
                bool due = false;
                {
                    std::lock_guard<std::mutex> lk(g_overlay_mu);
                    due = (g_overlay.auto_clear_at != 0 && GetTickCount64() >= g_overlay.auto_clear_at);
                }
                if (due) render_overlay(hwnd);
            }
            return 0;
        case WM_DISPLAYCHANGE: {
            int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
            int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
            int vw = std::max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
            int vh = std::max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));
            SetWindowPos(hwnd, HWND_TOPMOST, vx, vy, vw, vh, SWP_NOACTIVATE);
            render_overlay(hwnd);
            return 0;
        }
        case WM_APP_SHUTDOWN:
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcW(hwnd, msg, wp, lp);
    }
}

void hook_thread_main(std::promise<void> ready) {
    MSG dummy{};
    PeekMessageW(&dummy, nullptr, WM_USER, WM_USER, PM_NOREMOVE);
    g_hook_thread_id.store(GetCurrentThreadId());
    HINSTANCE hInst = GetModuleHandleW(nullptr);
    g_kb_hook.store(SetWindowsHookExW(WH_KEYBOARD_LL, LowLevelKeyboardProc, hInst, 0));
    g_mouse_hook.store(SetWindowsHookExW(WH_MOUSE_LL, LowLevelMouseProc, hInst, 0));
    ready.set_value();

    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    if (HHOOK h = g_kb_hook.exchange(nullptr)) UnhookWindowsHookEx(h);
    if (HHOOK h = g_mouse_hook.exchange(nullptr)) UnhookWindowsHookEx(h);
    g_hook_thread_id.store(0);
}

void overlay_thread_main(std::promise<void> ready) {
    MSG dummy{};
    PeekMessageW(&dummy, nullptr, WM_USER, WM_USER, PM_NOREMOVE);
    g_overlay_thread_id.store(GetCurrentThreadId());
    HINSTANCE hInst = GetModuleHandleW(nullptr);
    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = OverlayWndProc;
    wc.hInstance = hInst;
    wc.lpszClassName = L"MaimiDesktopPilotOverlay";
    RegisterClassExW(&wc);

    int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
    int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
    int vw = std::max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
    int vh = std::max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));

    HWND ov = CreateWindowExW(
        WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        wc.lpszClassName, L"", WS_POPUP, vx, vy, vw, vh,
        nullptr, nullptr, hInst, nullptr);
    g_overlay_hwnd.store(ov);

    if (!ov) {
        g_overlay_thread_id.store(0);
        ready.set_value();
        return;
    }
    SetTimer(ov, TIMER_AUTOCLEAR, 250, nullptr);
    ready.set_value();

    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    g_overlay_hwnd.store(nullptr);
    g_overlay_thread_id.store(0);
}

void post_overlay_redraw() {
    if (HWND ov = g_overlay_hwnd.load()) PostMessageW(ov, WM_APP_REDRAW, 0, 0);
}

void update_overlay_box(bool active, RECT rc, const std::wstring& label, DWORD duration_ms = 0) {
    {
        std::lock_guard<std::mutex> lk(g_overlay_mu);
        g_overlay.box.active = active;
        g_overlay.box.rect = rc;
        g_overlay.box.label = label;
        g_overlay.auto_clear_at = duration_ms > 0 ? (GetTickCount64() + duration_ms) : 0;
    }
    post_overlay_redraw();
}

void update_overlay_cursor(bool show, POINT pt) {
    {
        std::lock_guard<std::mutex> lk(g_overlay_mu);
        g_overlay.show_cursor = show;
        g_overlay.cursor_pos = pt;
    }
    post_overlay_redraw();
}

void update_overlay_banner(bool show, const std::wstring& text = L"") {
    {
        std::lock_guard<std::mutex> lk(g_overlay_mu);
        g_overlay.show_banner = show;
        g_overlay.banner_text = text;
        if (!show) {
            g_overlay.box.active = false;
            g_overlay.show_cursor = false;
        }
    }
    post_overlay_redraw();
}

// ---------------------------------------------------------------------------
// Bound Windows Whitelist & Cached UIA Elements
// ---------------------------------------------------------------------------
struct BoundWindow {
    HWND hwnd = nullptr;
    DWORD pid = 0;
    std::string process;
    std::string title;
};

struct CachedElement {
    int id = 0;
    HWND hwnd = nullptr;
    RECT rect{0, 0, 0, 0};
    std::string control_type;
    std::string name;
    std::string automation_id;
    bool enabled = true;
    bool is_password = false;
    bool offscreen = false;
    bool has_toggle = false;
    bool toggled = false;
};

std::vector<BoundWindow> g_bound_windows;
std::map<int, CachedElement> g_cached_elements;
HWND g_cached_win_hwnd = nullptr;
RECT g_cached_win_rect{0, 0, 0, 0};
uint64_t g_last_ui_hash = 0;
ULONGLONG g_inspected_at = 0;
IUIAutomation* g_uia = nullptr;

bool window_geometry_drifted(HWND h) {
    if (!h || h != g_cached_win_hwnd) return false;
    RECT cur{};
    if (!GetWindowRect(h, &cur)) return true;
    constexpr LONG kTol = 4;
    return std::abs(cur.left - g_cached_win_rect.left) > kTol ||
           std::abs(cur.top - g_cached_win_rect.top) > kTol ||
           std::abs(cur.right - g_cached_win_rect.right) > kTol ||
           std::abs(cur.bottom - g_cached_win_rect.bottom) > kTol;
}

bool point_hits_cached_password(HWND target, int sx, int sy) {
    for (const auto& kv : g_cached_elements) {
        const auto& el = kv.second;
        if (!el.is_password || el.hwnd != target) continue;
        if (sx >= el.rect.left - 2 && sx <= el.rect.right + 2 &&
            sy >= el.rect.top - 2 && sy <= el.rect.bottom + 2) {
            return true;
        }
    }
    return false;
}

bool current_selection(const BoundWindow& bw);
bool is_hwnd_bound(HWND h) {
    for (const auto& bw : g_bound_windows) {
        if (bw.hwnd == h) return current_selection(bw);
    }
    return false;
}

HWND default_bound_hwnd() {
    for (const auto& bw : g_bound_windows) {
        if (is_hwnd_bound(bw.hwnd)) return bw.hwnd;
    }
    return nullptr;
}

bool is_window_in_bound_scope(HWND candidate, HWND target) {
    if (!candidate || !target || !is_hwnd_bound(target)) return false;
    HWND root = GetAncestor(candidate, GA_ROOT);
    if (!root) root = candidate;
    if (root == target) return true;
    DWORD targetPid = 0, candPid = 0;
    DWORD targetTid = GetWindowThreadProcessId(target, &targetPid);
    DWORD candTid = GetWindowThreadProcessId(root, &candPid);
    if (!targetPid || !candPid || candPid != targetPid || candPid == GetCurrentProcessId()) return false;
    if (is_sensitive_process(process_basename(candPid))) return false;
    if (GetLastActivePopup(target) == root) return true;
    HWND cur = root;
    for (int depth = 0; depth < 16 && cur; ++depth) {
        if (cur == target) return true;
        HWND owner = GetWindow(cur, GW_OWNER);
        if (!owner || owner == cur) break;
        cur = GetAncestor(owner, GA_ROOT);
    }
    // Allow transient menus/dropdowns/IME popups on the same GUI thread, while
    // strictly rejecting unrelated captioned top-level windows of the same PID.
    if (candTid && candTid == targetTid) {
        LONG_PTR style = GetWindowLongPtrW(root, GWL_STYLE);
        const bool hasPopup = (style & WS_POPUP) != 0;
        const bool hasCaption = (style & WS_CAPTION) == WS_CAPTION;
        wchar_t cls[64]{};
        GetClassNameW(root, cls, 64);
        const bool isMenuClass = (wcscmp(cls, L"#32768") == 0 || wcscmp(cls, L"ComboLBox") == 0);
        if (isMenuClass || (hasPopup && !hasCaption)) return true;
    }
    return false;
}

bool point_inside_bound_window(int sx, int sy, HWND preferred = nullptr) {
    POINT pt{sx, sy};
    HWND at = WindowFromPoint(pt);
    if (!at || !preferred) return false;
    return is_window_in_bound_scope(at, preferred);
}

// ---------------------------------------------------------------------------
// Window Enumeration
// ---------------------------------------------------------------------------
std::string get_window_title(HWND h) {
    int len = GetWindowTextLengthW(h);
    if (len <= 0) return {};
    std::wstring buf(static_cast<size_t>(len) + 1, L'\0');
    int got = GetWindowTextW(h, buf.data(), len + 1);
    buf.resize(static_cast<size_t>(std::max(0, got)));
    return to_utf8(buf);
}

// The picker runs on the interactive desktop. No unselected titles leave
// this process. A selection expires even if the client keeps polling.
constexpr ULONGLONG kTaskMs = 300000;
ULONGLONG g_expires = 0;
std::vector<BoundWindow> g_selected;

bool current_selection(const BoundWindow& bw) {
    DWORD pid = 0;
    if (GetTickCount64() >= g_expires || g_interrupted.load()) return false;
    if (!IsWindowVisible(bw.hwnd) || GetAncestor(bw.hwnd, GA_ROOT) != bw.hwnd) return false;
    DWORD cloaked = 0;
    if (SUCCEEDED(DwmGetWindowAttribute(bw.hwnd, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked != 0)
        return false;
    return GetWindowThreadProcessId(bw.hwnd, &pid) && pid != 0 && pid == bw.pid &&
        pid != GetCurrentProcessId() && !is_sensitive_process(bw.process) &&
        !is_uipi_blocked_process(pid) && process_basename(pid) == bw.process;
}

struct Picker {
    const jmin::Array& options;
    std::vector<int> chosen;
    ULONGLONG deadline;
    HFONT font = nullptr;
};

std::wstring display_name(const std::string& text) {
    std::wstring value = to_wide(text);
    for (auto& c : value) {
        if (c < 32 || (c >= 0x2028 && c <= 0x202e) ||
            (c >= 0x2066 && c <= 0x2069)) c = L' ';
    }
    return value;
}

INT_PTR CALLBACK picker_proc(HWND dialog, UINT message, WPARAM wp, LPARAM lp) {
    constexpr int listId = 101;
    if (message == WM_INITDIALOG) {
        auto* p = reinterpret_cast<Picker*>(lp);
        SetWindowLongPtrW(dialog, DWLP_USER, lp);
        SetWindowTextW(dialog, L"麦米桌面操控 · 仅本次任务");

        POINT cur{};
        GetCursorPos(&cur);
        MONITORINFO mi{};
        mi.cbSize = sizeof(mi);
        HMONITOR mon = MonitorFromPoint(cur, MONITOR_DEFAULTTOPRIMARY);
        const bool hasMon = GetMonitorInfoW(mon, &mi) != FALSE;
        if (hasMon) {
            // Move to target monitor first so GetDpiForWindow reflects that monitor's DPI.
            SetWindowPos(dialog, nullptr, mi.rcWork.left + 32, mi.rcWork.top + 32, 0, 0,
                         SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
        }

        UINT dpi = GetDpiForWindow(dialog);
        if (dpi == 0) dpi = 96;
        auto sc = [dpi](int px) -> int { return MulDiv(px, static_cast<int>(dpi), 96); };

        p->font = CreateFontW(
            -MulDiv(10, static_cast<int>(dpi), 72), 0, 0, 0, FW_NORMAL,
            FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE,
            L"Microsoft YaHei UI");
        HFONT useFont = p->font ? p->font : static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));

        const int clientW = sc(560);
        const int clientH = sc(390);
        RECT wr{0, 0, clientW, clientH};
        AdjustWindowRectExForDpi(&wr, static_cast<DWORD>(GetWindowLongPtrW(dialog, GWL_STYLE)),
                                 FALSE, static_cast<DWORD>(GetWindowLongPtrW(dialog, GWL_EXSTYLE)), dpi);
        const int winW = wr.right - wr.left;
        const int winH = wr.bottom - wr.top;
        int posX = 120, posY = 120;
        if (hasMon) {
            posX = mi.rcWork.left + (mi.rcWork.right - mi.rcWork.left - winW) / 2;
            posY = mi.rcWork.top + (mi.rcWork.bottom - mi.rcWork.top - winH) / 2;
        }
        SetWindowPos(dialog, HWND_TOPMOST, posX, posY, winW, winH, SWP_SHOWWINDOW);

        auto add = [&](LPCWSTR type, LPCWSTR text, DWORD style, int id,
                       int x, int y, int w, int h) {
            HWND control = CreateWindowExW(0, type, text, WS_CHILD | WS_VISIBLE | style,
                x, y, w, h, dialog, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)),
                GetModuleHandleW(nullptr), nullptr);
            if (control) SendMessageW(control, WM_SETFONT, reinterpret_cast<WPARAM>(useFont), TRUE);
            return control;
        };

        const int pad = sc(16);
        const int innerW = clientW - pad * 2;
        HWND label = add(
            L"STATIC",
            L"选择 1 至 3 个窗口，最长 5 分钟。所选窗口内的普通操作会连续执行（移动鼠标或连按两次 Esc 可随时接管）；"
            L"截图以及提交、审批、删除、发送等高风险操作会单独弹窗确认。请先关闭敏感内容，30 秒未选择将自动取消。",
            SS_LEFT, 100, pad, sc(14), innerW, sc(68));
        const int listY = sc(90);
        const int listH = sc(232);
        HWND list = add(
            L"LISTBOX", L"",
            WS_TABSTOP | WS_BORDER | WS_VSCROLL | WS_HSCROLL |
            LBS_NOINTEGRALHEIGHT | LBS_MULTIPLESEL | LBS_NOTIFY,
            listId, pad, listY, innerW, listH);
        const int btnY = sc(338);
        const int btnH = sc(34);
        const int cancelW = sc(104);
        const int okW = sc(128);
        HWND cancel = add(L"BUTTON", L"取消", WS_TABSTOP | BS_DEFPUSHBUTTON, IDCANCEL,
                          clientW - pad - okW - sc(10) - cancelW, btnY, cancelW, btnH);
        HWND accept = add(L"BUTTON", L"选择并开始", WS_TABSTOP | BS_PUSHBUTTON, IDOK,
                          clientW - pad - okW, btnY, okW, btnH);
        if (!label || !list || !cancel || !accept || !SetTimer(dialog, 1, 250, nullptr)) {
            EndDialog(dialog, IDCANCEL);
            return TRUE;
        }
        EnableWindow(accept, FALSE);
        SendMessageW(dialog, DM_SETDEFID, IDCANCEL, 0);

        HDC dc = GetDC(list);
        HGDIOBJ oldFont = dc ? SelectObject(dc, useFont) : nullptr;
        int maxExtent = 0;
        for (const auto& opt : p->options) {
            auto line = display_name(opt.get("process").as_string()) + L"   ·   " +
                        display_name(opt.get("title").as_string());
            if (SendMessageW(list, LB_ADDSTRING, 0, reinterpret_cast<LPARAM>(line.c_str())) < 0) {
                if (dc) { SelectObject(dc, oldFont); ReleaseDC(list, dc); }
                KillTimer(dialog, 1);
                EndDialog(dialog, IDCANCEL);
                return TRUE;
            }
            SIZE sz{};
            if (dc && GetTextExtentPoint32W(dc, line.c_str(), static_cast<int>(line.size()), &sz)) {
                maxExtent = std::max<int>(maxExtent, static_cast<int>(sz.cx));
            }
        }
        if (dc) { SelectObject(dc, oldFont); ReleaseDC(list, dc); }
        if (maxExtent + sc(24) > innerW) {
            SendMessageW(list, LB_SETHORIZONTALEXTENT, static_cast<WPARAM>(maxExtent + sc(24)), 0);
        }

        SetForegroundWindow(dialog);
        SetFocus(list);
        return FALSE;
    }
    auto* p = reinterpret_cast<Picker*>(GetWindowLongPtrW(dialog, DWLP_USER));
    if (message == WM_DESTROY) {
        KillTimer(dialog, 1);
        if (p && p->font) {
            DeleteObject(p->font);
            p->font = nullptr;
        }
        return FALSE;
    }
    if (!p) return FALSE;
    if (message == WM_CLOSE || (message == WM_TIMER && GetTickCount64() >= p->deadline) ||
        (message == WM_COMMAND && LOWORD(wp) == IDCANCEL)) {
        KillTimer(dialog, 1);
        EndDialog(dialog, IDCANCEL);
        return TRUE;
    }
    if (message != WM_COMMAND) return FALSE;
    HWND list = GetDlgItem(dialog, listId);
    const LRESULT count = SendMessageW(list, LB_GETSELCOUNT, 0, 0);
    const bool valid = count >= 1 && count <= 3;
    if (LOWORD(wp) == listId && HIWORD(wp) == LBN_SELCHANGE) {
        EnableWindow(GetDlgItem(dialog, IDOK), valid);
        return TRUE;
    }
    if (LOWORD(wp) != IDOK || !valid || GetTickCount64() >= p->deadline) return FALSE;
    int indices[3]{};
    if (SendMessageW(list, LB_GETSELITEMS, 3, reinterpret_cast<LPARAM>(indices)) != count) {
        KillTimer(dialog, 1);
        EndDialog(dialog, IDCANCEL);
        return TRUE;
    }
    p->chosen.assign(indices, indices + count);
    KillTimer(dialog, 1);
    EndDialog(dialog, IDOK);
    return TRUE;
}

jmin::Value choose_windows(const jmin::Array& options) {
    const jmin::Object denied{{"ok",false},{"error","USER_DENIED"}};
    if (options.empty()) return jmin::Object{{"ok",false},{"error","NO_VISIBLE_WINDOWS"}};
    // Empty menu, default class, empty title. Children are created in WM_INITDIALOG.
    struct alignas(4) Template { DLGTEMPLATE base; WORD menu,klass,title; } tpl{};
    static_assert(offsetof(Template,menu)==sizeof(DLGTEMPLATE));
    tpl.base.style = WS_CAPTION|WS_SYSMENU|WS_POPUP|DS_MODALFRAME|DS_CENTER;
    tpl.base.dwExtendedStyle = WS_EX_TOPMOST;
    tpl.base.cx = 348;
    tpl.base.cy = 210;
    Picker p{options,{},GetTickCount64()+30000};
    if (DialogBoxIndirectParamW(GetModuleHandleW(nullptr),&tpl.base,nullptr,picker_proc,
        reinterpret_cast<LPARAM>(&p)) != IDOK || GetTickCount64() >= p.deadline ||
        p.chosen.empty() || p.chosen.size()>3) return denied;
    g_expires = GetTickCount64()+kTaskMs;
    jmin::Array approved;
    for (int i : p.chosen) {
        if (i < 0 || static_cast<size_t>(i)>=options.size()) return denied;
        const auto& opt = options[static_cast<size_t>(i)];
        BoundWindow bw{hex_to_hwnd(opt.get("hwnd").as_string()),
            static_cast<DWORD>(opt.get("pid").as_int()),opt.get("process").as_string(),
            opt.get("title").as_string()};
        if (!current_selection(bw)) return denied;
        bw.title = get_window_title(bw.hwnd);
        jmin::Value updated = opt;
        if (updated.is_object()) std::get<jmin::Object>(updated.data)["title"] = bw.title;
        approved.push_back(std::move(updated));
    }
    for (const auto& opt : approved) {
        g_selected.push_back({hex_to_hwnd(opt.get("hwnd").as_string()),
            static_cast<DWORD>(opt.get("pid").as_int()),opt.get("process").as_string(),
            opt.get("title").as_string()});
    }
    return jmin::Object{{"ok",true},{"windows",std::move(approved)}};
}

jmin::Value cmd_stop(const jmin::Value&);
jmin::Value cmd_list_windows() {
    cmd_stop(jmin::Value{});

    struct Ctx { jmin::Array list; HWND fg; };
    Ctx ctx{{}, GetForegroundWindow()};

    EnumWindows([](HWND h, LPARAM lp) -> BOOL {
        auto* c = reinterpret_cast<Ctx*>(lp);
        if (h == g_overlay_hwnd.load()) return TRUE;
        if (!IsWindowVisible(h)) return TRUE;
        if (IsIconic(h)) return TRUE;

        DWORD cloaked = 0;
        if (SUCCEEDED(DwmGetWindowAttribute(h, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked != 0)
            return TRUE;

        std::string title = get_window_title(h);
        if (title.empty()) return TRUE;

        wchar_t cls[64]{};
        if (GetClassNameW(h, cls, 64) > 0) {
            if (wcscmp(cls, L"Progman") == 0 || wcscmp(cls, L"WorkerW") == 0) return TRUE;
        }

        RECT r{};
        if (!GetWindowRect(h, &r)) return TRUE;
        int w = r.right - r.left;
        int hgt = r.bottom - r.top;
        if (w < 80 || hgt < 50) return TRUE;

        DWORD pid = 0;
        GetWindowThreadProcessId(h, &pid);
        if (pid == GetCurrentProcessId()) return TRUE;

        std::string proc = process_basename(pid);
        if (proc.empty() || pid == GetCurrentProcessId() || is_sensitive_process(proc) || is_uipi_blocked_process(pid)) return TRUE;

        jmin::Object item;
        item["hwnd"] = hwnd_to_hex(h);
        item["pid"] = static_cast<int64_t>(pid);
        item["process"] = proc;
        item["title"] = title;
        item["focused"] = (h == c->fg);
        item["bound"] = is_hwnd_bound(h);
        jmin::Object ro;
        ro["x"] = static_cast<int64_t>(r.left);
        ro["y"] = static_cast<int64_t>(r.top);
        ro["w"] = static_cast<int64_t>(w);
        ro["h"] = static_cast<int64_t>(hgt);
        item["rect"] = std::move(ro);
        c->list.push_back(std::move(item));
        return TRUE;
    }, reinterpret_cast<LPARAM>(&ctx));

    return choose_windows(ctx.list);
}

jmin::Value cmd_bind_windows(const jmin::Value& req) {
    const auto& arr = req.get("hwnds").as_array();
    if (arr.empty() || arr.size() > 3) {
        return jmin::Object{{"ok", false}, {"error", "INVALID_BIND_COUNT"}, {"message", "每次任务须绑定 1 至 3 个白名单窗口。"}};
    }

    std::vector<BoundWindow> next;
    jmin::Array bound_info;
    for (const auto& item : arr) {
        HWND h = hex_to_hwnd(item.as_string());
        if (!h || !IsWindow(h) || !IsWindowVisible(h) || GetAncestor(h, GA_ROOT) != h || h == g_overlay_hwnd.load()) {
            return jmin::Object{{"ok", false}, {"error", "WINDOW_NOT_FOUND"}, {"message", "指定窗口不存在或已关闭。"}};
        }
        DWORD pid = 0;
        GetWindowThreadProcessId(h, &pid);
        std::string proc = process_basename(pid);
        if (!pid || pid == GetCurrentProcessId() || proc.empty() || is_sensitive_process(proc)) {
            return jmin::Object{{"ok", false}, {"error", "SENSITIVE_WINDOW_BLOCKED"}, {"message", "禁止绑定密码管理或系统安全认证窗口。"}};
        }
        if (is_uipi_blocked_process(pid)) {
            return jmin::Object{{"ok", false}, {"error", "ELEVATED_WINDOW_UNSUPPORTED"}, {"message", "目标窗口为管理员权限运行，普通权限桌面操控无法安全驱动，请手动操作。"}};
        }
        BoundWindow bw{h, pid, proc, get_window_title(h)};
        const auto chosen = std::find_if(g_selected.begin(),g_selected.end(),
            [&](const BoundWindow& approved) {
                return approved.hwnd == h && approved.pid == pid &&
                    approved.process == proc && current_selection(approved);
            });
        if (chosen == g_selected.end() || std::any_of(next.begin(),next.end(),
                [h](const BoundWindow& other){return other.hwnd==h;})) {
            return jmin::Object{{"ok",false},{"error","WINDOW_SELECTION_REQUIRED"}};
        }
        next.push_back(bw);
        bound_info.push_back(jmin::Object{
            {"hwnd", hwnd_to_hex(h)}, {"pid", static_cast<int64_t>(pid)},
            {"process", proc}, {"title", bw.title}
        });
    }

    g_selected.clear(); // One bind only. A new target requires the local picker.
    g_bound_windows = std::move(next);
    g_inspected_at = 0;
    g_last_ui_hash = 0;
    g_cached_elements.clear();
    g_cached_win_hwnd = nullptr;
    g_cached_win_rect = RECT{0, 0, 0, 0};
    clear_interrupt();

    return jmin::Object{{"ok", true}, {"bound_windows", std::move(bound_info)}};
}

// ---------------------------------------------------------------------------
// Fast UIA Tree Inspection (System 1)
// ---------------------------------------------------------------------------
std::string control_type_name(CONTROLTYPEID ct) {
    switch (ct) {
        case UIA_ButtonControlTypeId: return "Button";
        case UIA_EditControlTypeId: return "Edit";
        case UIA_ComboBoxControlTypeId: return "ComboBox";
        case UIA_CheckBoxControlTypeId: return "CheckBox";
        case UIA_RadioButtonControlTypeId: return "RadioButton";
        case UIA_ListItemControlTypeId: return "ListItem";
        case UIA_MenuItemControlTypeId: return "MenuItem";
        case UIA_TabItemControlTypeId: return "TabItem";
        case UIA_TreeItemControlTypeId: return "TreeItem";
        case UIA_HyperlinkControlTypeId: return "Hyperlink";
        case UIA_DocumentControlTypeId: return "Document";
        case UIA_TextControlTypeId: return "Text";
        case UIA_DataItemControlTypeId: return "DataItem";
        case UIA_TableControlTypeId: return "Table";
        case UIA_ListControlTypeId: return "List";
        case UIA_MenuControlTypeId: return "Menu";
        case UIA_ToolBarControlTypeId: return "ToolBar";
        case UIA_WindowControlTypeId: return "Window";
        case UIA_PaneControlTypeId: return "Pane";
        default: return "Other";
    }
}

bool is_interactive_control(CONTROLTYPEID ct) {
    switch (ct) {
        case UIA_ButtonControlTypeId:
        case UIA_EditControlTypeId:
        case UIA_ComboBoxControlTypeId:
        case UIA_CheckBoxControlTypeId:
        case UIA_RadioButtonControlTypeId:
        case UIA_ListItemControlTypeId:
        case UIA_MenuItemControlTypeId:
        case UIA_TabItemControlTypeId:
        case UIA_TreeItemControlTypeId:
        case UIA_HyperlinkControlTypeId:
        case UIA_DocumentControlTypeId:
        case UIA_DataItemControlTypeId:
            return true;
        default:
            return false;
    }
}

uint64_t fnv1a_mix(uint64_t h, const std::string& s) {
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ULL;
    }
    return h;
}

bool is_focused_element_password() {
    // Unknown password state must block text input.
    if (!g_uia) return true;
    IUIAutomationElement* el = nullptr;
    if (FAILED(g_uia->GetFocusedElement(&el)) || !el) return true;
    BOOL is_pwd = FALSE;
    const HRESULT classified = el->get_CurrentIsPassword(&is_pwd);
    el->Release();
    return FAILED(classified) || is_pwd != FALSE;
}

struct InspectResult {
    bool ok = false;
    std::string error;
    HWND hwnd = nullptr;
    std::string title;
    std::string process;
    RECT win_rect{0, 0, 0, 0};
    std::vector<CachedElement> elements;
    uint64_t ui_hash = 0;
    double elapsed_ms = 0.0;
};

InspectResult run_inspect_ui(HWND target, int max_elements = 140, int max_depth = 12, bool include_text = true) {
    (void)max_depth;
    InspectResult res;
    auto t0 = std::chrono::steady_clock::now();

    if (!target) target = default_bound_hwnd();
    if (!target || !is_hwnd_bound(target)) {
        res.error = "WINDOW_NOT_BOUND";
        return res;
    }
    if (IsIconic(target)) {
        res.error = "WINDOW_MINIMIZED";
        return res;
    }
    if (!g_uia) {
        res.error = "UIA_UNAVAILABLE";
        return res;
    }

    res.hwnd = target;
    res.title = get_window_title(target);
    DWORD pid = 0;
    GetWindowThreadProcessId(target, &pid);
    res.process = process_basename(pid);
    GetWindowRect(target, &res.win_rect);

    IUIAutomationElement* root = nullptr;
    if (FAILED(g_uia->ElementFromHandle(target, &root)) || !root) {
        res.error = "UIA_ELEMENT_FAILED";
        return res;
    }

    // Build a single server-side bulk cache + filter request (1 COM round-trip instead of 200+)
    IUIAutomationCacheRequest* cacheReq = nullptr;
    IUIAutomationCondition* ctrlCond = nullptr;
    IUIAutomationCondition* offCond = nullptr;
    IUIAutomationCondition* visCond = nullptr;
    IUIAutomationCondition* typeOrCond = nullptr;
    IUIAutomationCondition* finalCond = nullptr;
    IUIAutomationElementArray* elemArr = nullptr;

    auto release_all = [&]() {
        if (elemArr) elemArr->Release();
        if (finalCond) finalCond->Release();
        if (typeOrCond) typeOrCond->Release();
        if (visCond) visCond->Release();
        if (offCond) offCond->Release();
        if (ctrlCond) ctrlCond->Release();
        if (cacheReq) cacheReq->Release();
        if (root) root->Release();
    };

    if (FAILED(g_uia->CreateCacheRequest(&cacheReq)) || !cacheReq) {
        release_all();
        res.error = "UIA_CACHE_FAILED";
        return res;
    }

    cacheReq->AddProperty(UIA_ControlTypePropertyId);
    cacheReq->AddProperty(UIA_IsOffscreenPropertyId);
    cacheReq->AddProperty(UIA_IsEnabledPropertyId);
    cacheReq->AddProperty(UIA_IsPasswordPropertyId);
    cacheReq->AddProperty(UIA_BoundingRectanglePropertyId);
    cacheReq->AddProperty(UIA_NamePropertyId);
    cacheReq->AddProperty(UIA_AutomationIdPropertyId);
    cacheReq->AddPattern(UIA_TogglePatternId);
    cacheReq->AddProperty(UIA_ToggleToggleStatePropertyId);

    if (SUCCEEDED(g_uia->get_ControlViewCondition(&ctrlCond)) && ctrlCond) {
        cacheReq->put_TreeFilter(ctrlCond);
    }

    std::vector<CONTROLTYPEID> wanted = {
        UIA_ButtonControlTypeId,
        UIA_EditControlTypeId,
        UIA_ComboBoxControlTypeId,
        UIA_CheckBoxControlTypeId,
        UIA_RadioButtonControlTypeId,
        UIA_ListItemControlTypeId,
        UIA_MenuItemControlTypeId,
        UIA_TabItemControlTypeId,
        UIA_TreeItemControlTypeId,
        UIA_HyperlinkControlTypeId,
        UIA_DocumentControlTypeId,
        UIA_DataItemControlTypeId,
    };
    if (include_text) wanted.push_back(UIA_TextControlTypeId);

    std::vector<IUIAutomationCondition*> typeConds;
    typeConds.reserve(wanted.size());
    for (CONTROLTYPEID ct : wanted) {
        VARIANT v;
        VariantInit(&v);
        v.vt = VT_I4;
        v.lVal = ct;
        IUIAutomationCondition* c = nullptr;
        if (SUCCEEDED(g_uia->CreatePropertyCondition(UIA_ControlTypePropertyId, v, &c)) && c) {
            typeConds.push_back(c);
        }
    }

    if (!typeConds.empty()) {
        g_uia->CreateOrConditionFromNativeArray(typeConds.data(), static_cast<int>(typeConds.size()), &typeOrCond);
    }
    for (auto* c : typeConds) c->Release();

    VARIANT vTrue;
    VariantInit(&vTrue);
    vTrue.vt = VT_BOOL;
    vTrue.boolVal = VARIANT_TRUE;
    if (SUCCEEDED(g_uia->CreatePropertyCondition(UIA_IsOffscreenPropertyId, vTrue, &offCond)) && offCond) {
        g_uia->CreateNotCondition(offCond, &visCond);
    }

    if (typeOrCond && visCond) {
        g_uia->CreateAndCondition(typeOrCond, visCond, &finalCond);
    } else if (typeOrCond) {
        finalCond = typeOrCond;
        finalCond->AddRef();
    } else {
        g_uia->CreateTrueCondition(&finalCond);
    }

    if (FAILED(root->FindAllBuildCache(TreeScope_Descendants, finalCond, cacheReq, &elemArr)) || !elemArr) {
        release_all();
        res.error = "UIA_FIND_FAILED";
        return res;
    }

    int total = 0;
    elemArr->get_Length(&total);

    uint64_t hash = 14695981039346656037ULL;
    hash = fnv1a_mix(hash, res.title);
    int next_id = 1;

    for (int i = 0; i < total && static_cast<int>(res.elements.size()) < max_elements; ++i) {
        IUIAutomationElement* el = nullptr;
        if (FAILED(elemArr->GetElement(i, &el)) || !el) continue;

        CONTROLTYPEID ct = 0;
        el->get_CachedControlType(&ct);
        BOOL offscreen = FALSE;
        el->get_CachedIsOffscreen(&offscreen);
        BOOL enabled = TRUE;
        el->get_CachedIsEnabled(&enabled);
        BOOL is_pwd = FALSE;
        if (FAILED(el->get_CachedIsPassword(&is_pwd))) is_pwd = TRUE;

        RECT rc{0, 0, 0, 0};
        el->get_CachedBoundingRectangle(&rc);
        int w = rc.right - rc.left;
        int h = rc.bottom - rc.top;

        BSTR bname = nullptr;
        el->get_CachedName(&bname);
        std::wstring wname = bname ? std::wstring(bname, SysStringLen(bname)) : L"";
        if (bname) SysFreeString(bname);
        if (wname.size() > 80) wname.resize(80);
        std::string name = to_utf8(wname);

        BSTR baid = nullptr;
        el->get_CachedAutomationId(&baid);
        std::wstring waid = baid ? std::wstring(baid, SysStringLen(baid)) : L"";
        if (baid) SysFreeString(baid);
        if (waid.size() > 64) waid.resize(64);
        std::string aid = to_utf8(waid);

        bool keep = !offscreen && w >= 4 && h >= 4 &&
                    (is_interactive_control(ct) || (include_text && ct == UIA_TextControlTypeId && !name.empty()));

        if (keep) {
            CachedElement ce;
            ce.id = next_id++;
            ce.hwnd = target;
            ce.rect = rc;
            ce.control_type = control_type_name(ct);
            if (!is_pwd) {
                ce.name = std::move(name);
                ce.automation_id = std::move(aid);
            }
            ce.enabled = (enabled != FALSE);
            ce.is_password = (is_pwd != FALSE);
            ce.offscreen = (offscreen != FALSE);

            // Do not query or return edit values, even for ordinary fields.

            if (ct == UIA_CheckBoxControlTypeId || ct == UIA_RadioButtonControlTypeId) {
                IUIAutomationTogglePattern* tp = nullptr;
                if (SUCCEEDED(el->GetCachedPatternAs(UIA_TogglePatternId, IID_PPV_ARGS(&tp))) && tp) {
                    ToggleState ts = ToggleState_Off;
                    if (SUCCEEDED(tp->get_CachedToggleState(&ts))) {
                        ce.has_toggle = true;
                        ce.toggled = (ts == ToggleState_On);
                    }
                    tp->Release();
                }
            }

            hash = fnv1a_mix(hash, ce.control_type);
            hash = fnv1a_mix(hash, ce.name);
            if (ce.has_toggle) hash = fnv1a_mix(hash, ce.toggled ? "1" : "0");
            hash ^= static_cast<uint64_t>((rc.left << 16) ^ rc.top ^ (w << 8) ^ h);
            res.elements.push_back(std::move(ce));
        }

        el->Release();
    }

    release_all();

    auto t1 = std::chrono::steady_clock::now();
    res.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    res.ui_hash = hash;
    res.ok = true;
    return res;
}

jmin::Value cmd_inspect_ui(const jmin::Value& req) {
    HWND target = req.has("hwnd") ? hex_to_hwnd(req.get("hwnd").as_string()) : default_bound_hwnd();
    int max_el = static_cast<int>(std::clamp<int64_t>(req.get("max_elements").as_int(140), 10, 300));
    int max_depth = static_cast<int>(std::clamp<int64_t>(req.get("max_depth").as_int(12), 2, 20));
    bool inc_text = req.get("include_text").as_bool(true);

    InspectResult res = run_inspect_ui(target, max_el, max_depth, inc_text);
    if (!res.ok) {
        std::string msg = res.error == "WINDOW_MINIMIZED"
            ? "目标窗口已最小化，请先还原窗口或使用 focus_window 后重试。"
            : "请先绑定目标窗口（pilot_bind_window）。";
        return jmin::Object{{"ok", false}, {"error", res.error}, {"message", msg}};
    }

    g_cached_elements.clear();
    g_cached_win_hwnd = res.hwnd;
    g_cached_win_rect = res.win_rect;
    g_inspected_at = GetTickCount64();
    jmin::Array arr;
    for (const auto& el : res.elements) {
        g_cached_elements[el.id] = el;
        jmin::Object o;
        o["id"] = static_cast<int64_t>(el.id);
        o["type"] = el.control_type;
        o["name"] = el.name;
        if (!el.automation_id.empty()) o["automation_id"] = el.automation_id;
        o["enabled"] = el.enabled;
        if (el.is_password) o["is_password"] = true;
        if (el.has_toggle) o["checked"] = el.toggled;
        o["rect"] = jmin::Object{
            {"x", static_cast<int64_t>(el.rect.left)},
            {"y", static_cast<int64_t>(el.rect.top)},
            {"w", static_cast<int64_t>(el.rect.right - el.rect.left)},
            {"h", static_cast<int64_t>(el.rect.bottom - el.rect.top)}
        };
        o["cx"] = static_cast<int64_t>((el.rect.left + el.rect.right) / 2);
        o["cy"] = static_cast<int64_t>((el.rect.top + el.rect.bottom) / 2);
        arr.push_back(std::move(o));
    }
    g_last_ui_hash = res.ui_hash;

    char hbuf[32];
    std::snprintf(hbuf, sizeof(hbuf), "%016llx", static_cast<unsigned long long>(res.ui_hash));

    return jmin::Object{
        {"ok", true},
        {"hwnd", hwnd_to_hex(res.hwnd)},
        {"title", res.title},
        {"process", res.process},
        {"rect", jmin::Object{
            {"x", static_cast<int64_t>(res.win_rect.left)},
            {"y", static_cast<int64_t>(res.win_rect.top)},
            {"w", static_cast<int64_t>(res.win_rect.right - res.win_rect.left)},
            {"h", static_cast<int64_t>(res.win_rect.bottom - res.win_rect.top)}
        }},
        {"ui_hash", std::string(hbuf)},
        {"elapsed_ms", res.elapsed_ms},
        {"element_count", static_cast<int64_t>(arr.size())},
        {"elements", std::move(arr)}
    };
}

// ---------------------------------------------------------------------------
// In-Memory Window-Scoped Screenshot (Zero Disk Writes!)
// ---------------------------------------------------------------------------
bool get_encoder_clsid(const wchar_t* mime, CLSID* out) {
    UINT num = 0, size = 0;
    Gdiplus::GetImageEncodersSize(&num, &size);
    if (size == 0) return false;
    std::vector<uint8_t> buf(size);
    auto* codecs = reinterpret_cast<Gdiplus::ImageCodecInfo*>(buf.data());
    Gdiplus::GetImageEncoders(num, size, codecs);
    for (UINT i = 0; i < num; ++i) {
        if (wcscmp(codecs[i].MimeType, mime) == 0) {
            *out = codecs[i].Clsid;
            return true;
        }
    }
    return false;
}

jmin::Value cmd_capture(const jmin::Value& req) {
    auto t0 = std::chrono::steady_clock::now();
    HWND target = req.has("hwnd") ? hex_to_hwnd(req.get("hwnd").as_string()) : default_bound_hwnd();
    if (!target || !is_hwnd_bound(target)) {
        return jmin::Object{{"ok", false}, {"error", "WINDOW_NOT_BOUND"}, {"message", "只能截取已绑定白名单的窗口画面。"}};
    }
    if (IsIconic(target)) {
        return jmin::Object{{"ok", false}, {"error", "WINDOW_MINIMIZED"}, {"message", "目标窗口已最小化，无法截图，请先还原窗口。"}};
    }

    // Require recent inspect_ui on this bound window (for password-box discovery),
    // but allow empty UIA trees so System 2 visual fallback works on Canvas/CAD apps.
    if (!g_inspected_at || GetTickCount64() - g_inspected_at > 60000 ||
        g_cached_win_hwnd != target || window_geometry_drifted(target)) {
        return jmin::Object{{"ok", false}, {"error", "STALE_UI_TREE"}};
    }
    int max_w = static_cast<int>(std::clamp<int64_t>(req.get("max_width").as_int(1280), 320, 1920));
    bool annotate = req.get("annotate").as_bool(true);
    std::string fmt = to_lower_ascii(req.get("format").as_string());
    if (fmt != "png") fmt = "jpeg";

    RECT wr{};
    if (!GetWindowRect(target, &wr)) {
        return jmin::Object{{"ok", false}, {"error", "WINDOW_RECT_FAILED"}};
    }
    int src_w = wr.right - wr.left;
    int src_h = wr.bottom - wr.top;
    if (src_w <= 0 || src_h <= 0) {
        return jmin::Object{{"ok", false}, {"error", "WINDOW_EMPTY"}};
    }

    HDC screenDC = GetDC(nullptr);
    HDC capDC = CreateCompatibleDC(screenDC);
    HBITMAP capBmp = CreateCompatibleBitmap(screenDC, src_w, src_h);
    HGDIOBJ old = SelectObject(capDC, capBmp);

    // Strictly window-scoped capture via PrintWindow (does NOT capture other windows!).
    BOOL ok = PrintWindow(target, capDC, PW_RENDERFULLCONTENT);
    if (!ok) ok = PrintWindow(target, capDC, 0);
    // Never fall back to copying pixels from the composed desktop.
    if (!is_hwnd_bound(target) || window_geometry_drifted(target)) ok = FALSE;

    SelectObject(capDC, old);
    DeleteDC(capDC);
    ReleaseDC(nullptr, screenDC);

    if (!ok) {
        DeleteObject(capBmp);
        return jmin::Object{{"ok", false}, {"error", "CAPTURE_FAILED"}};
    }

    double scale = (src_w > max_w) ? (static_cast<double>(max_w) / static_cast<double>(src_w)) : 1.0;
    int dst_w = std::max(1, static_cast<int>(std::round(src_w * scale)));
    int dst_h = std::max(1, static_cast<int>(std::round(src_h * scale)));

    Gdiplus::Bitmap srcImg(capBmp, nullptr);
    Gdiplus::Bitmap dstImg(dst_w, dst_h, PixelFormat24bppRGB);
    int redacted_pwd = 0;
    {
        Gdiplus::Graphics g(&dstImg);
        g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
        g.SetSmoothingMode(Gdiplus::SmoothingModeAntiAlias);
        g.DrawImage(&srcImg, 0, 0, dst_w, dst_h);

        // Mask recognized password rectangles. This is not general-purpose DLP.
        if (!g_cached_elements.empty()) {
            Gdiplus::SolidBrush maskBg(Gdiplus::Color(255, 11, 20, 17));
            Gdiplus::Pen maskEdge(Gdiplus::Color(255, 52, 211, 153), 1.5f);
            Gdiplus::SolidBrush maskFg(Gdiplus::Color(255, 167, 243, 208));
            Gdiplus::FontFamily mff(L"Microsoft YaHei UI");
            Gdiplus::Font mfont(&mff, 11.0f, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            for (const auto& kv : g_cached_elements) {
                const auto& el = kv.second;
                if (el.hwnd != target || !el.is_password) continue;
                Gdiplus::REAL rx = static_cast<Gdiplus::REAL>((el.rect.left - wr.left) * scale);
                Gdiplus::REAL ry = static_cast<Gdiplus::REAL>((el.rect.top - wr.top) * scale);
                Gdiplus::REAL rw = static_cast<Gdiplus::REAL>((el.rect.right - el.rect.left) * scale);
                Gdiplus::REAL rh = static_cast<Gdiplus::REAL>((el.rect.bottom - el.rect.top) * scale);
                if (rw < 4 || rh < 4) continue;
                g.FillRectangle(&maskBg, rx, ry, rw, rh);
                g.DrawRectangle(&maskEdge, rx, ry, rw, rh);
                if (rw >= 64 && rh >= 14) {
                    g.DrawString(L"[密码区已遮蔽]", -1, &mfont, Gdiplus::PointF(rx + 6.0f, ry + 3.0f), &maskFg);
                }
                ++redacted_pwd;
            }
        }

        // Optional Set-of-Mark numbered overlay directly in RAM for hybrid visual grounding
        if (annotate && !g_cached_elements.empty()) {
            Gdiplus::Pen pen(Gdiplus::Color(220, 16, 185, 129), 1.5f);
            Gdiplus::SolidBrush tagBg(Gdiplus::Color(225, 7, 17, 14));
            Gdiplus::SolidBrush tagFg(Gdiplus::Color(255, 100, 232, 172));
            Gdiplus::FontFamily ff(L"Segoe UI");
            Gdiplus::Font font(&ff, 11.0f, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            for (const auto& kv : g_cached_elements) {
                const auto& el = kv.second;
                if (el.hwnd != target || el.control_type == "Text" || el.is_password) continue;
                Gdiplus::REAL rx = static_cast<Gdiplus::REAL>((el.rect.left - wr.left) * scale);
                Gdiplus::REAL ry = static_cast<Gdiplus::REAL>((el.rect.top - wr.top) * scale);
                Gdiplus::REAL rw = static_cast<Gdiplus::REAL>((el.rect.right - el.rect.left) * scale);
                Gdiplus::REAL rh = static_cast<Gdiplus::REAL>((el.rect.bottom - el.rect.top) * scale);
                if (rw < 4 || rh < 4) continue;
                g.DrawRectangle(&pen, rx, ry, rw, rh);
                std::wstring num = std::to_wstring(el.id);
                Gdiplus::REAL tw = static_cast<Gdiplus::REAL>(num.size() * 7 + 8);
                g.FillRectangle(&tagBg, rx, ry, tw, 15.0f);
                g.DrawString(num.c_str(), -1, &font, Gdiplus::PointF(rx + 3.0f, ry + 1.0f), &tagFg);
            }
        }
    }
    DeleteObject(capBmp);

    CLSID clsid{};
    const wchar_t* mime = (fmt == "png") ? L"image/png" : L"image/jpeg";
    if (!get_encoder_clsid(mime, &clsid)) {
        return jmin::Object{{"ok", false}, {"error", "ENCODER_UNAVAILABLE"}};
    }

    IStream* stream = nullptr;
    if (FAILED(CreateStreamOnHGlobal(nullptr, TRUE, &stream)) || !stream) {
        return jmin::Object{{"ok", false}, {"error", "STREAM_FAILED"}};
    }

    Gdiplus::EncoderParameters ep{};
    ULONG quality = 78;
    ep.Count = 1;
    ep.Parameter[0].Guid = Gdiplus::EncoderQuality;
    ep.Parameter[0].Type = Gdiplus::EncoderParameterValueTypeLong;
    ep.Parameter[0].NumberOfValues = 1;
    ep.Parameter[0].Value = &quality;

    Gdiplus::Status st = (fmt == "jpeg") ? dstImg.Save(stream, &clsid, &ep) : dstImg.Save(stream, &clsid, nullptr);
    if (st != Gdiplus::Ok) {
        stream->Release();
        return jmin::Object{{"ok", false}, {"error", "ENCODE_FAILED"}};
    }

    HGLOBAL hMem = nullptr;
    GetHGlobalFromStream(stream, &hMem);
    SIZE_T byteLen = GlobalSize(hMem);
    void* ptr = GlobalLock(hMem);
    std::string b64;
    if (ptr && byteLen > 0) {
        b64 = base64_encode(static_cast<const uint8_t*>(ptr), static_cast<size_t>(byteLen));
    }
    if (ptr) GlobalUnlock(hMem);
    stream->Release();

    auto t1 = std::chrono::steady_clock::now();
    double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    return jmin::Object{
        {"ok", true},
        {"hwnd", hwnd_to_hex(target)},
        {"mime", fmt == "png" ? "image/png" : "image/jpeg"},
        {"width", static_cast<int64_t>(dst_w)},
        {"height", static_cast<int64_t>(dst_h)},
        {"scale", scale},
        {"window_rect", jmin::Object{
            {"x", static_cast<int64_t>(wr.left)}, {"y", static_cast<int64_t>(wr.top)},
            {"w", static_cast<int64_t>(src_w)}, {"h", static_cast<int64_t>(src_h)}
        }},
        {"bytes", static_cast<int64_t>(byteLen)},
        {"elapsed_ms", ms},
        {"persisted_to_disk", false},
        {"redacted_password_fields", static_cast<int64_t>(redacted_pwd)},
        {"data_base64", std::move(b64)}
    };
}

// ---------------------------------------------------------------------------
// Input Injection & Smooth Virtual Cursor
// ---------------------------------------------------------------------------
bool interruptible_sleep(int ms) {
    int left = ms;
    while (left > 0) {
        if (g_interrupted.load()) return false;
        int chunk = std::min(left, 20);
        Sleep(static_cast<DWORD>(chunk));
        left -= chunk;
    }
    return !g_interrupted.load();
}

bool send_mouse_abs(int sx, int sy, DWORD flags, DWORD mouseData = 0) {
    int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
    int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
    int vw = std::max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
    int vh = std::max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));
    LONG nx = static_cast<LONG>(std::llround(((sx - vx) * 65535.0) / std::max(1, vw - 1)));
    LONG ny = static_cast<LONG>(std::llround(((sy - vy) * 65535.0) / std::max(1, vh - 1)));
    INPUT in{};
    in.type = INPUT_MOUSE;
    in.mi.dx = nx;
    in.mi.dy = ny;
    in.mi.mouseData = mouseData;
    in.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK | flags;
    UINT sent = SendInput(1, &in, sizeof(INPUT));
    g_human_anchor_set.store(false);
    if (sent != 1) {
        g_input_blocked.store(true);
        return false;
    }
    return true;
}

bool glide_cursor(int tx, int ty, int steps = 5) {
    POINT cur{};
    GetCursorPos(&cur);
    for (int i = 1; i <= steps; ++i) {
        if (g_interrupted.load()) return false;
        double t = static_cast<double>(i) / static_cast<double>(steps);
        int x = static_cast<int>(std::lround(cur.x + (tx - cur.x) * t));
        int y = static_cast<int>(std::lround(cur.y + (ty - cur.y) * t));
        if (!send_mouse_abs(x, y, 0)) return false;
        update_overlay_cursor(true, POINT{x, y});
        if (i < steps && !interruptible_sleep(10)) return false;
    }
    return !g_interrupted.load();
}

bool send_click(int sx, int sy, const std::string& button) {
    if (!glide_cursor(sx, sy, 5)) return false;
    if (button == "right") {
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_RIGHTDOWN)) return false;
        if (!interruptible_sleep(18)) return false;
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_RIGHTUP)) return false;
    } else if (button == "double") {
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTDOWN)) return false;
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTUP)) return false;
        if (!interruptible_sleep(35)) return false;
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTDOWN)) return false;
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTUP)) return false;
    } else {
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTDOWN)) return false;
        if (!interruptible_sleep(18)) return false;
        if (!send_mouse_abs(sx, sy, MOUSEEVENTF_LEFTUP)) return false;
    }
    return !g_interrupted.load();
}

bool send_unicode_text(const std::string& utf8) {
    std::wstring ws = to_wide(utf8);
    if (ws.empty()) return true;
    std::vector<INPUT> inputs;
    inputs.reserve(ws.size() * 2);
    for (wchar_t ch : ws) {
        if (ch == L'\r') continue;
        if (ch == L'\n') {
            INPUT down{}; down.type = INPUT_KEYBOARD; down.ki.wVk = VK_RETURN;
            INPUT up = down; up.ki.dwFlags = KEYEVENTF_KEYUP;
            inputs.push_back(down);
            inputs.push_back(up);
            continue;
        }
        INPUT down{};
        down.type = INPUT_KEYBOARD;
        down.ki.wScan = ch;
        down.ki.dwFlags = KEYEVENTF_UNICODE;
        INPUT up = down;
        up.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
        inputs.push_back(down);
        inputs.push_back(up);
    }
    // Send in small chunks so Esc interrupts even long text cleanly
    for (size_t i = 0; i < inputs.size(); i += 16) {
        if (g_interrupted.load()) return false;
        UINT cnt = static_cast<UINT>(std::min<size_t>(16, inputs.size() - i));
        if (SendInput(cnt, &inputs[i], sizeof(INPUT)) < cnt) {
            g_input_blocked.store(true);
            return false;
        }
        if (i + cnt < inputs.size() && !interruptible_sleep(5)) return false;
    }
    return !g_interrupted.load();
}

WORD map_vk(const std::string& raw) {
    std::string k = to_lower_ascii(raw);
    if (k == "ctrl" || k == "control") return VK_CONTROL;
    if (k == "alt" || k == "menu") return VK_MENU;
    if (k == "shift") return VK_SHIFT;
    if (k == "win" || k == "meta") return VK_LWIN;
    if (k == "enter" || k == "return") return VK_RETURN;
    if (k == "tab") return VK_TAB;
    if (k == "esc" || k == "escape") return VK_ESCAPE;
    if (k == "space") return VK_SPACE;
    if (k == "backspace" || k == "back") return VK_BACK;
    if (k == "delete" || k == "del") return VK_DELETE;
    if (k == "home") return VK_HOME;
    if (k == "end") return VK_END;
    if (k == "pageup" || k == "pgup") return VK_PRIOR;
    if (k == "pagedown" || k == "pgdn") return VK_NEXT;
    if (k == "up") return VK_UP;
    if (k == "down") return VK_DOWN;
    if (k == "left") return VK_LEFT;
    if (k == "right") return VK_RIGHT;
    if (k.size() == 1) {
        char c = k[0];
        if (c >= 'a' && c <= 'z') return static_cast<WORD>('A' + (c - 'a'));
        if (c >= '0' && c <= '9') return static_cast<WORD>(c);
    }
    if (k.size() >= 2 && k[0] == 'f') {
        try {
            int fn = std::stoi(k.substr(1));
            if (fn >= 1 && fn <= 12) return static_cast<WORD>(VK_F1 + fn - 1);
        } catch (...) {}
    }
    return 0;
}

bool send_hotkey(const std::vector<std::string>& keys) {
    std::vector<WORD> vks;
    for (const auto& k : keys) {
        WORD vk = map_vk(k);
        if (!vk) return false;
        vks.push_back(vk);
    }
    if (vks.empty()) return false;
    std::vector<INPUT> seq;
    for (WORD vk : vks) {
        INPUT in{}; in.type = INPUT_KEYBOARD; in.ki.wVk = vk;
        seq.push_back(in);
    }
    for (auto it = vks.rbegin(); it != vks.rend(); ++it) {
        INPUT in{}; in.type = INPUT_KEYBOARD; in.ki.wVk = *it; in.ki.dwFlags = KEYEVENTF_KEYUP;
        seq.push_back(in);
    }
    UINT total = static_cast<UINT>(seq.size());
    if (SendInput(total, seq.data(), sizeof(INPUT)) < total) {
        g_input_blocked.store(true);
        return false;
    }
    return !g_interrupted.load();
}

bool focus_window_safe(HWND h) {
    if (!h || !is_hwnd_bound(h)) return false;
    if (IsIconic(h)) ShowWindow(h, SW_RESTORE);
    SetForegroundWindow(h);
    if (GetForegroundWindow() == h) return true;
    // Brief retry via AttachThreadInput to current foreground window if needed
    HWND fg = GetForegroundWindow();
    DWORD curTid = GetCurrentThreadId();
    DWORD fgTid = fg ? GetWindowThreadProcessId(fg, nullptr) : 0;
    DWORD dstTid = GetWindowThreadProcessId(h, nullptr);
    if (fgTid && fgTid != curTid) AttachThreadInput(curTid, fgTid, TRUE);
    if (dstTid && dstTid != curTid) AttachThreadInput(curTid, dstTid, TRUE);
    BringWindowToTop(h);
    SetForegroundWindow(h);
    if (dstTid && dstTid != curTid) AttachThreadInput(curTid, dstTid, FALSE);
    if (fgTid && fgTid != curTid) AttachThreadInput(curTid, fgTid, FALSE);
    return GetForegroundWindow() == h;
}

bool contains_risky_keyword_native(const std::string& s);
bool timed_approval(const std::wstring& msg, const wchar_t* title);
bool is_foreground_in_target_scope(HWND target);
bool g_batch_risk_approved = false;

bool is_actionable_risk_control(CONTROLTYPEID ct) {
    switch (ct) {
        case UIA_ButtonControlTypeId:
        case UIA_HyperlinkControlTypeId:
        case UIA_MenuItemControlTypeId:
        case UIA_ListItemControlTypeId:
        case UIA_SplitButtonControlTypeId:
            return true;
        default:
            return false;
    }
}

bool is_focused_element_risky_native(HWND target, std::string* out_name = nullptr) {
    if (!g_uia || !target || !is_foreground_in_target_scope(target)) return false;
    IUIAutomationElement* el = nullptr;
    if (FAILED(g_uia->GetFocusedElement(&el)) || !el) return false;
    CONTROLTYPEID ct = 0;
    el->get_CurrentControlType(&ct);
    if (!is_actionable_risk_control(ct)) {
        el->Release();
        return false;
    }
    BSTR bname = nullptr;
    BSTR baid = nullptr;
    el->get_CurrentName(&bname);
    el->get_CurrentAutomationId(&baid);
    std::string name = bname ? to_utf8(std::wstring(bname, SysStringLen(bname))) : "";
    std::string aid = baid ? to_utf8(std::wstring(baid, SysStringLen(baid))) : "";
    if (bname) SysFreeString(bname);
    if (baid) SysFreeString(baid);
    el->Release();
    if (contains_risky_keyword_native(name) || contains_risky_keyword_native(aid)) {
        if (out_name) *out_name = !name.empty() ? name : aid;
        return true;
    }
    return false;
}

bool prompt_runtime_focus_risk(HWND target, const std::string& desc, const std::string& focusName) {
    g_executing_batch.store(false);
    update_overlay_banner(false);
    std::wstring msg = L"执行期间焦点移至高风险控件，已暂停当前步骤：\n  " +
        display_name(desc) + L" [" + display_name(focusName).substr(0, 40) + L"]\n" +
        L"已执行的前序步骤不会自动撤销。\n本次所选窗口";
    for (const auto& bw : g_bound_windows) {
        msg += L"\n  " + display_name(bw.process) + L"   " + display_name(bw.title).substr(0, 70);
    }
    msg += L"\n\n是否继续执行当前批次？默认拒绝，20 秒后失效。";
    const bool ok = timed_approval(msg, L"麦米桌面操控 · 运行时高风险确认");
    if (ok) {
        g_batch_risk_approved = true;
        g_human_anchor_set.store(false);
        if (!is_foreground_in_target_scope(target)) {
            focus_window_safe(target);
            interruptible_sleep(35);
        }
        g_executing_batch.store(true);
        update_overlay_banner(true, L"麦米桌面操控中 · 连按两次 Esc 或移动鼠标立即接管");
    }
    return ok;
}

bool point_hits_risky_cached_element(HWND target, int sx, int sy, std::string* out_name = nullptr) {
    for (const auto& kv : g_cached_elements) {
        const auto& el = kv.second;
        if (el.hwnd != target) continue;
        if (sx >= el.rect.left - 2 && sx <= el.rect.right + 2 &&
            sy >= el.rect.top - 2 && sy <= el.rect.bottom + 2) {
            if (contains_risky_keyword_native(el.name) || contains_risky_keyword_native(el.automation_id)) {
                if (out_name) *out_name = !el.name.empty() ? el.name : el.automation_id;
                return true;
            }
        }
    }
    return false;
}

bool is_foreground_in_target_scope(HWND target) {
    if (!target || !is_hwnd_bound(target)) return false;
    HWND fg = GetForegroundWindow();
    if (!fg) return false;
    return is_window_in_bound_scope(fg, target);
}

bool is_activation_hotkey_native(const std::vector<std::string>& keys) {
    if (keys.size() != 1) return false;
    std::string k = to_lower_ascii(keys[0]);
    return k == "enter" || k == "return" || k == "space";
}

// ---------------------------------------------------------------------------
// Atomic Batch Execution (Skydive-style rapid action sequences)
// ---------------------------------------------------------------------------
jmin::Value cmd_act_batch(const jmin::Value& req) {
    auto t0 = std::chrono::steady_clock::now();
    HWND target = req.has("hwnd") ? hex_to_hwnd(req.get("hwnd").as_string()) : default_bound_hwnd();
    if (!target || !is_hwnd_bound(target)) {
        g_batch_risk_approved = false;
        return jmin::Object{{"ok", false}, {"error", "WINDOW_NOT_BOUND"}, {"message", "请先绑定目标窗口再执行操作。"}};
    }
    const auto& steps = req.get("actions").as_array();
    if (steps.empty() || steps.size() > 25) {
        g_batch_risk_approved = false;
        return jmin::Object{{"ok", false}, {"error", "INVALID_BATCH_SIZE"}, {"message", "单批动作须在 1 到 25 步之间。"}};
    }
    if (!g_kb_hook.load() || !g_mouse_hook.load() || !g_overlay_hwnd.load()) {
        g_batch_risk_approved = false;
        return jmin::Object{{"ok", false}, {"error", "TAKEOVER_UNAVAILABLE"}};
    }
    clear_interrupt();
    g_input_blocked.store(false);
    g_human_anchor_set.store(false);
    g_executing_batch.store(true);
    update_overlay_banner(true, L"麦米桌面操控中 · 连按两次 Esc 或移动鼠标立即接管");

    if (!is_foreground_in_target_scope(target)) {
        focus_window_safe(target);
        interruptible_sleep(40);
    }

    int completed = 0;
    bool mutated = false;
    std::string stop_error;
    std::string stop_message;
    jmin::Array trace;

    for (size_t idx = 0; idx < steps.size(); ++idx) {
        if (g_interrupted.load()) {
            stop_error = "USER_INTERRUPTED";
            stop_message = "用户已物理接管（" + get_interrupt_reason() + "），操作已立即中止。";
            break;
        }
        if (!is_hwnd_bound(target)) {
            stop_error = "WINDOW_CLOSED";
            stop_message = "目标窗口已关闭。";
            break;
        }

        const auto& st = steps[idx];
        std::string kind = st.get("type").as_string();
        std::string label = st.get("label").as_string();

        if (kind == "focus_window") {
            HWND h = st.has("hwnd") ? hex_to_hwnd(st.get("hwnd").as_string()) : target;
            if (!is_hwnd_bound(h)) {
                stop_error = "WINDOW_NOT_BOUND";
                stop_message = "拒绝切换到未绑定白名单的窗口。";
                break;
            }
            if (h != target && g_cached_win_hwnd != h) {
                g_cached_elements.clear();
                g_cached_win_hwnd = nullptr;
                g_cached_win_rect = RECT{};
            }
            target = h;
            focus_window_safe(target);
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"ok", true}});
        } else if (kind == "click_element") {
            int eid = static_cast<int>(st.get("element_id").as_int(0));
            auto it = g_cached_elements.find(eid);
            if (it == g_cached_elements.end()) {
                stop_error = "ELEMENT_NOT_FOUND";
                stop_message = "未找到控件 ID，请重新调用 pilot_inspect_ui 刷新控件树。";
                break;
            }
            const auto& el = it->second;
            if (el.is_password) {
                stop_error = "PASSWORD_FIELD_BLOCKED";
                stop_message = "禁止点击或操作密码输入框。";
                break;
            }
            if (el.hwnd != target || !is_hwnd_bound(el.hwnd)) {
                stop_error = "WINDOW_NOT_BOUND";
                stop_message = "控件所属窗口不在白名单内。";
                break;
            }
            if (window_geometry_drifted(el.hwnd)) {
                stop_error = "STALE_UI_TREE";
                stop_message = "目标窗口位置或大小已变化，请先重新调用 pilot_inspect_ui 刷新控件坐标。";
                break;
            }
            int cx = (el.rect.left + el.rect.right) / 2;
            int cy = (el.rect.top + el.rect.bottom) / 2;
            if (!is_foreground_in_target_scope(el.hwnd)) focus_window_safe(el.hwnd);
            if (!point_inside_bound_window(cx, cy, el.hwnd)) {
                stop_error = "TARGET_OUTSIDE_BOUND_WINDOW";
                stop_message = "目标坐标已被非白名单窗口遮挡或移出范围。";
                break;
            }
            std::wstring cap = to_wide(label.empty() ? ("点击 [" + std::to_string(eid) + "] " + el.name) : label);
            update_overlay_box(true, el.rect, cap);
            std::string btn = st.get("button").as_string();
            if (!send_click(cx, cy, btn.empty() ? "left" : btn)) {
                stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                stop_message = g_input_blocked.load() ? "点击被 Windows 安全策略（UIPI/管理员权限）拦截。" : ("用户已接管（" + get_interrupt_reason() + "）。");
                break;
            }
            mutated = true;
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"element_id", static_cast<int64_t>(eid)}, {"x", static_cast<int64_t>(cx)}, {"y", static_cast<int64_t>(cy)}, {"ok", true}});
        } else if (kind == "click") {
            RECT wr{};
            GetWindowRect(target, &wr);
            int sx = st.has("rel_x") ? (wr.left + static_cast<int>(st.get("rel_x").as_int())) : static_cast<int>(st.get("x").as_int());
            int sy = st.has("rel_y") ? (wr.top + static_cast<int>(st.get("rel_y").as_int())) : static_cast<int>(st.get("y").as_int());
            if (!is_foreground_in_target_scope(target)) focus_window_safe(target);
            if (point_hits_cached_password(target, sx, sy)) {
                stop_error = "PASSWORD_FIELD_BLOCKED";
                stop_message = "坐标命中密码输入框，已拒绝点击。";
                break;
            }
            std::string hitRiskName;
            if (!g_batch_risk_approved && point_hits_risky_cached_element(target, sx, sy, &hitRiskName)) {
                if (!prompt_runtime_focus_risk(target, "坐标点击高风险控件", hitRiskName)) {
                    stop_error = g_interrupted.load() ? "USER_INTERRUPTED" : "USER_DENIED";
                    stop_message = g_interrupted.load() ? "用户已接管。" : "员工拒绝了高风险点击确认。";
                    break;
                }
            }
            if (!point_inside_bound_window(sx, sy, target)) {
                stop_error = "TARGET_OUTSIDE_BOUND_WINDOW";
                stop_message = "坐标超出白名单窗口范围，已拒绝点击。";
                break;
            }
            RECT b{sx - 18, sy - 14, sx + 18, sy + 14};
            update_overlay_box(true, b, to_wide(label.empty() ? "点击目标位置" : label));
            std::string btn = st.get("button").as_string();
            if (!send_click(sx, sy, btn.empty() ? "left" : btn)) {
                stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                stop_message = g_input_blocked.load() ? "点击被 Windows 安全策略（UIPI/管理员权限）拦截。" : ("用户已接管（" + get_interrupt_reason() + "）。");
                break;
            }
            mutated = true;
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"x", static_cast<int64_t>(sx)}, {"y", static_cast<int64_t>(sy)}, {"ok", true}});
        } else if (kind == "type_text") {
            if (st.has("element_id")) {
                int eid = static_cast<int>(st.get("element_id").as_int(0));
                auto it = g_cached_elements.find(eid);
                if (it == g_cached_elements.end()) {
                    stop_error = "ELEMENT_NOT_FOUND";
                    stop_message = "未找到目标输入框控件 ID。";
                    break;
                }
                if (it->second.is_password) {
                    stop_error = "PASSWORD_FIELD_BLOCKED";
                    stop_message = "安全策略禁止向密码框输入内容。";
                    break;
                }
                if (it->second.hwnd != target || !is_hwnd_bound(it->second.hwnd)) {
                    stop_error = "WINDOW_NOT_BOUND";
                    stop_message = "目标输入框所属窗口不在白名单内。";
                    break;
                }
                if (window_geometry_drifted(it->second.hwnd)) {
                    stop_error = "STALE_UI_TREE";
                    stop_message = "目标窗口位置或大小已变化，请先重新调用 pilot_inspect_ui 刷新控件坐标。";
                    break;
                }
                int cx = (it->second.rect.left + it->second.rect.right) / 2;
                int cy = (it->second.rect.top + it->second.rect.bottom) / 2;
                if (!is_foreground_in_target_scope(it->second.hwnd)) focus_window_safe(it->second.hwnd);
                if (!point_inside_bound_window(cx, cy, it->second.hwnd)) {
                    stop_error = "TARGET_OUTSIDE_BOUND_WINDOW";
                    stop_message = "目标输入框被非白名单窗口遮挡或移出范围。";
                    break;
                }
                update_overlay_box(true, it->second.rect, to_wide(label.empty() ? ("输入文本 → " + it->second.name) : label));
                if (!send_click(cx, cy, "left") || !interruptible_sleep(45)) {
                    stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                    stop_message = g_input_blocked.load() ? "点击被 Windows 安全策略（UIPI/管理员权限）拦截。" : "用户已接管。";
                    break;
                }
            }
            if (!is_foreground_in_target_scope(target)) {
                focus_window_safe(target);
                interruptible_sleep(25);
            }
            if (!is_foreground_in_target_scope(target)) {
                stop_error = "TARGET_LOST_FOCUS";
                stop_message = "焦点已离开当前绑定窗口，已中止键盘操作。";
                break;
            }
            if (is_focused_element_password()) {
                stop_error = "PASSWORD_FIELD_BLOCKED";
                stop_message = "当前焦点为密码输入框，已拒绝输入。";
                break;
            }
            std::string txt = st.get("text").as_string();
            if (txt.size() > 4000) {
                stop_error = "TEXT_TOO_LONG";
                stop_message = "单步输入文本超过 4000 字节上限。";
                break;
            }
            const bool has_newline = (txt.find('\n') != std::string::npos || txt.find('\r') != std::string::npos);
            std::string focusRiskName;
            if (!g_batch_risk_approved && (has_newline || st.get("clear_first").as_bool(false)) &&
                is_focused_element_risky_native(target, &focusRiskName)) {
                if (!prompt_runtime_focus_risk(target, "向高风险控件输入", focusRiskName)) {
                    stop_error = g_interrupted.load() ? "USER_INTERRUPTED" : "USER_DENIED";
                    stop_message = g_interrupted.load() ? "用户已接管。" : "员工拒绝了高风险输入确认。";
                    break;
                }
            }
            if (st.get("clear_first").as_bool(false)) {
                if (!send_hotkey({"ctrl", "a"}) || !interruptible_sleep(25) ||
                    !send_hotkey({"backspace"}) || !interruptible_sleep(25)) {
                    stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                    stop_message = g_input_blocked.load() ? "键盘输入被 Windows 安全策略拦截。" : "用户已接管。";
                    break;
                }
            }
            if (!send_unicode_text(txt)) {
                stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                stop_message = g_input_blocked.load() ? "文本输入被 Windows 安全策略（UIPI/管理员权限）拦截。" : "用户已接管。";
                break;
            }
            mutated = true;
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"chars", static_cast<int64_t>(txt.size())}, {"ok", true}});
        } else if (kind == "hotkey") {
            if (!is_foreground_in_target_scope(target)) {
                focus_window_safe(target);
                interruptible_sleep(25);
            }
            if (!is_foreground_in_target_scope(target)) {
                stop_error = "TARGET_LOST_FOCUS";
                stop_message = "焦点已离开当前绑定窗口，已中止键盘操作。";
                break;
            }
            if (is_focused_element_password()) {
                stop_error = "PASSWORD_FIELD_BLOCKED";
                stop_message = "当前焦点为密码输入框，已拒绝快捷键操作。";
                break;
            }
            std::vector<std::string> keys;
            for (const auto& kv : st.get("keys").as_array()) keys.push_back(kv.as_string());
            std::string focusRiskName;
            if (!g_batch_risk_approved && is_activation_hotkey_native(keys) && is_focused_element_risky_native(target, &focusRiskName)) {
                if (!prompt_runtime_focus_risk(target, "按键触发高风险控件", focusRiskName)) {
                    stop_error = g_interrupted.load() ? "USER_INTERRUPTED" : "USER_DENIED";
                    stop_message = g_interrupted.load() ? "用户已接管。" : "员工拒绝了高风险按键确认。";
                    break;
                }
            }
            if (!send_hotkey(keys)) {
                stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : (g_interrupted.load() ? "USER_INTERRUPTED" : "INVALID_HOTKEY");
                stop_message = g_input_blocked.load() ? "快捷键被 Windows 安全策略（UIPI/管理员权限）拦截。" : (g_interrupted.load() ? "用户已接管。" : "不支持的快捷键组合。");
                break;
            }
            mutated = true;
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"ok", true}});
        } else if (kind == "scroll") {
            int delta = static_cast<int>(st.get("delta").as_int(-3)) * WHEEL_DELTA;
            POINT cur{};
            GetCursorPos(&cur);
            HWND scroll_target = target;
            if (st.has("element_id")) {
                auto it = g_cached_elements.find(static_cast<int>(st.get("element_id").as_int(0)));
                if (it == g_cached_elements.end()) {
                    stop_error = "ELEMENT_NOT_FOUND";
                    stop_message = "未找到滚动目标控件 ID。";
                    break;
                }
                if (it->second.hwnd != target || !is_hwnd_bound(it->second.hwnd)) {
                    stop_error = "WINDOW_NOT_BOUND";
                    stop_message = "滚动目标所属窗口不在白名单内。";
                    break;
                }
                scroll_target = it->second.hwnd;
                cur.x = (it->second.rect.left + it->second.rect.right) / 2;
                cur.y = (it->second.rect.top + it->second.rect.bottom) / 2;
            } else if (!point_inside_bound_window(cur.x, cur.y, target)) {
                RECT wr{};
                GetWindowRect(target, &wr);
                cur.x = (wr.left + wr.right) / 2;
                cur.y = (wr.top + wr.bottom) / 2;
            }
            if (!is_foreground_in_target_scope(scroll_target)) focus_window_safe(scroll_target);
            if (!point_inside_bound_window(cur.x, cur.y, scroll_target)) {
                stop_error = "TARGET_OUTSIDE_BOUND_WINDOW";
                stop_message = "滚动位置被非白名单窗口遮挡，已拒绝滚动。";
                break;
            }
            if (!glide_cursor(cur.x, cur.y, 3) || !send_mouse_abs(cur.x, cur.y, MOUSEEVENTF_WHEEL, static_cast<DWORD>(delta))) {
                stop_error = g_input_blocked.load() ? "INPUT_BLOCKED" : "USER_INTERRUPTED";
                stop_message = g_input_blocked.load() ? "滚动操作被 Windows 安全策略（UIPI/管理员权限）拦截。" : "用户已接管。";
                break;
            }
            mutated = true;
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"ok", true}});
        } else if (kind == "wait_ms") {
            int ms = static_cast<int>(std::clamp<int64_t>(st.get("ms").as_int(150), 10, 5000));
            if (!interruptible_sleep(ms)) {
                stop_error = "USER_INTERRUPTED";
                stop_message = "等待期间用户已接管。";
                break;
            }
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"ms", static_cast<int64_t>(ms)}, {"ok", true}});
        } else if (kind == "wait_ui_change") {
            int timeout_ms = static_cast<int>(std::clamp<int64_t>(st.get("timeout_ms").as_int(1500), 100, 8000));
            uint64_t before_hash = g_last_ui_hash;
            bool changed = false;
            auto wt0 = std::chrono::steady_clock::now();
            while (std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - wt0).count() < timeout_ms) {
                if (g_interrupted.load()) break;
                auto probe = run_inspect_ui(target, 120, 10, true);
                if (probe.ok && probe.ui_hash != before_hash) {
                    changed = true;
                    g_last_ui_hash = probe.ui_hash;
                    break;
                }
                if (!interruptible_sleep(80)) break;
            }
            if (g_interrupted.load()) {
                stop_error = "USER_INTERRUPTED";
                stop_message = "用户已接管。";
                break;
            }
            trace.push_back(jmin::Object{{"step", static_cast<int64_t>(idx)}, {"type", kind}, {"changed", changed}, {"ok", true}});
        } else {
            stop_error = "UNKNOWN_ACTION";
            stop_message = "未知动作类型: " + kind;
            break;
        }

        ++completed;
        if (idx + 1 < steps.size()) {
            int gap = static_cast<int>(std::clamp<int64_t>(st.get("delay_after_ms").as_int(45), 0, 1000));
            if (gap > 0 && !interruptible_sleep(gap)) {
                stop_error = "USER_INTERRUPTED";
                stop_message = "用户已物理接管（" + get_interrupt_reason() + "）。";
                break;
            }
        }
    }

    g_executing_batch.store(false);
    g_batch_risk_approved = false;
    if (mutated) {
        g_cached_elements.clear();
        g_cached_win_hwnd = nullptr;
        g_cached_win_rect = RECT{};
        g_inspected_at = 0;
    }
    update_overlay_banner(false);

    auto t1 = std::chrono::steady_clock::now();
    double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    jmin::Object out;
    out["ok"] = stop_error.empty();
    out["completed_steps"] = static_cast<int64_t>(completed);
    out["total_steps"] = static_cast<int64_t>(steps.size());
    out["cache_cleared"] = mutated;
    out["elapsed_ms"] = ms;
    out["trace"] = std::move(trace);
    if (!stop_error.empty()) {
        out["error"] = stop_error;
        out["message"] = stop_message;
    }
    return out;
}

jmin::Value cmd_highlight(const jmin::Value& req) {
    RECT rc{0, 0, 0, 0};
    std::string label = req.get("label").as_string();
    DWORD dur = static_cast<DWORD>(std::clamp<int64_t>(req.get("duration_ms").as_int(2500), 300, 15000));
    if (req.has("element_id")) {
        auto it = g_cached_elements.find(static_cast<int>(req.get("element_id").as_int(0)));
        if (it == g_cached_elements.end()) {
            return jmin::Object{{"ok", false}, {"error", "ELEMENT_NOT_FOUND"}};
        }
        rc = it->second.rect;
        if (label.empty()) label = it->second.name;
    } else if (req.has("rect")) {
        const auto& r = req.get("rect");
        rc.left = static_cast<LONG>(r.get("x").as_int());
        rc.top = static_cast<LONG>(r.get("y").as_int());
        rc.right = rc.left + static_cast<LONG>(r.get("w").as_int(60));
        rc.bottom = rc.top + static_cast<LONG>(r.get("h").as_int(30));
    } else {
        return jmin::Object{{"ok", false}, {"error", "MISSING_TARGET"}};
    }
    bool scoped = false;
    for (const auto& bw : g_bound_windows) {
        RECT outer{};
        if (is_hwnd_bound(bw.hwnd) && GetWindowRect(bw.hwnd, &outer) &&
            !IsRectEmpty(&rc) && outer.left <= rc.left && outer.right >= rc.right &&
            outer.top <= rc.top && outer.bottom >= rc.bottom) {
            scoped = true;
            break;
        }
    }
    if (!scoped) return jmin::Object{{"ok", false}, {"error", "TARGET_OUTSIDE_BOUND_WINDOW"}};
    clear_interrupt();
    update_overlay_box(true, rc, to_wide(label), dur);
    return jmin::Object{{"ok", true}, {"duration_ms", static_cast<int64_t>(dur)}};
}

// A local decision is consumed by this dispatch alone. Caller-provided labels,
// titles, text and permission flags never become part of this safety prompt.
thread_local ULONGLONG consent_deadline = 0;

void CALLBACK expire_consent(HWND, UINT, UINT_PTR, DWORD) {
    if (!g_interrupted.load() && (!consent_deadline || GetTickCount64() < consent_deadline)) return;
    EnumThreadWindows(GetCurrentThreadId(), [](HWND hwnd, LPARAM) -> BOOL {
        wchar_t cls[32]{};
        if (GetClassNameW(hwnd, cls, 32) > 0 && wcscmp(cls, L"#32770") == 0) {
            EndDialog(hwnd, IDCANCEL);
        }
        return TRUE;
    }, 0);
}

bool timed_approval(const std::wstring& msg, const wchar_t* title) {
    g_executing_batch.store(false);
    if (g_interrupted.load()) return false;
    consent_deadline = GetTickCount64() + 20000;
    const UINT_PTR timer = SetTimer(nullptr, 0, 200, expire_consent);
    if (!timer) {
        consent_deadline = 0;
        return false;
    }
    const int answer = MessageBoxW(nullptr, msg.c_str(), title,
                                   MB_YESNOCANCEL | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND | MB_DEFBUTTON2);
    const bool approved = answer == IDYES && !g_interrupted.load() && GetTickCount64() < consent_deadline;
    consent_deadline = 0;
    KillTimer(nullptr, timer);
    return approved && GetTickCount64() < g_expires;
}

bool is_risky_hotkey_native(const jmin::Array& keys) {
    bool has_ctrl = false, has_alt = false, has_shift = false, has_win = false;
    std::vector<std::string> rest;
    for (const auto& kv : keys) {
        std::string k = to_lower_ascii(kv.as_string());
        if (k == "ctrl" || k == "control") has_ctrl = true;
        else if (k == "alt" || k == "menu") has_alt = true;
        else if (k == "shift") has_shift = true;
        else if (k == "win" || k == "meta") has_win = true;
        else if (k == "return") rest.push_back("enter");
        else if (k == "del") rest.push_back("delete");
        else if (!k.empty()) rest.push_back(k);
    }
    if (rest.size() != 1) return false;
    const std::string& r = rest[0];
    if (has_alt && !has_ctrl && !has_win && (r == "f4" || r == "space")) return true;
    if (has_win && (r == "r" || r == "l")) return true;
    if (has_ctrl && has_alt && r == "delete") return true;
    if (has_ctrl && has_shift && r == "delete") return true;
    if (has_shift && r == "delete") return true;
    if (has_ctrl && !has_alt && !has_win && (r == "enter" || r == "w" || r == "q")) return true;
    return false;
}

bool is_ascii_word_char(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
}

bool has_word_bounded_token(const std::string& text, const char* token) {
    const size_t tlen = std::strlen(token);
    if (tlen == 0 || text.size() < tlen) return false;
    size_t pos = 0;
    while ((pos = text.find(token, pos)) != std::string::npos) {
        const bool leftOk = (pos == 0) || !is_ascii_word_char(static_cast<unsigned char>(text[pos - 1]));
        const bool rightOk = (pos + tlen >= text.size()) || !is_ascii_word_char(static_cast<unsigned char>(text[pos + tlen]));
        if (leftOk && rightOk) return true;
        pos += 1;
    }
    return false;
}

bool contains_risky_keyword_native(const std::string& s) {
    if (s.empty()) return false;
    std::string cn = s;
    static const char* kBenignCn[] = {
        "删除线", "覆盖率", "已删除", "已发送", "已审批", "已提交", "已付款", "已支付",
        "已发布", "已作废", "已驳回", "提交时间", "提交日期", "提交人", "提交记录", "提交状态",
        "审批进度", "审批状态", "审批记录", "审批历史", "审批时间", "发送时间", "发送记录", "发送状态",
        "付款方式", "付款日期", "付款时间", "付款记录", "付款状态", "支付方式", "支付时间", "支付状态",
        "发布时间", "发布日期", "发布说明", "发布记录", "删除记录", "推送记录", "推送时间", "推送状态"
    };
    for (const char* benign : kBenignCn) {
        const size_t blen = std::strlen(benign);
        size_t pos = 0;
        while ((pos = cn.find(benign, pos)) != std::string::npos) {
            cn.replace(pos, blen, " ");
            pos += 1;
        }
    }
    static const char* kCn[] = {
        "提交", "审批", "驳回", "发送", "发邮件", "群发", "删除", "移除",
        "清空", "卸载", "注销", "退出登录", "关机", "重启", "格式化",
        "覆盖", "支付", "付款", "转账", "下单", "作废", "发布", "推送"
    };
    for (const char* kw : kCn) {
        if (cn.find(kw) != std::string::npos) return true;
    }
    std::string lo = to_lower_ascii(s);
    static const char* kEn[] = {
        "submit", "approve", "reject", "send", "delete", "remove", "erase",
        "purge", "clear all", "uninstall", "format disk", "format drive", "format volume",
        "shutdown", "restart", "reboot", "pay", "payment", "transfer", "purchase",
        "publish", "deploy", "overwrite", "destroy", "drop", "terminate"
    };
    for (const char* kw : kEn) {
        if (has_word_bounded_token(lo, kw)) return true;
    }
    return false;
}

// Employee-selected 5-min window scope authorizes smooth read/navigate/click/type
// actions (with live overlay & instant Esc/mouse takeover). Screenshots always
// require native confirmation; high-risk batches require ONE native confirmation
// bound directly to this exact dispatch (never via an unbound global flag).
bool request_local_consent(const std::string& cmd, const jmin::Value& req) {
    g_batch_risk_approved = false;
    if (g_bound_windows.empty() ||
        !std::all_of(g_bound_windows.begin(), g_bound_windows.end(), current_selection)) return false;
    if (cmd == "inspect_ui" || cmd == "highlight") return true;
    std::wstring msg;
    const wchar_t* title = L"麦米桌面操控 · 本机单次确认";
    if (cmd == "capture") {
        msg = L"截取窗口图像并发送给模型。敏感信息可能未完全遮挡。";
    } else if (cmd == "act_batch") {
        const auto& steps = req.get("actions").as_array();
        if (steps.empty() || steps.size() > 25) return false;
        HWND stepTarget = req.has("hwnd") ? hex_to_hwnd(req.get("hwnd").as_string()) : default_bound_hwnd();
        bool isHighRisk = false;
        std::vector<std::wstring> riskLines;
        auto addRisk = [&](size_t idx, const std::wstring& desc) {
            isHighRisk = true;
            if (riskLines.size() < 6) {
                riskLines.push_back(L"  第 " + std::to_wstring(idx + 1) + L" 步: " + desc);
            }
        };

        for (size_t idx = 0; idx < steps.size(); ++idx) {
            const auto& st = steps[idx];
            const auto kind = st.get("type").as_string();
            if (kind == "focus_window") {
                if (st.has("hwnd")) stepTarget = hex_to_hwnd(st.get("hwnd").as_string());
                continue;
            }
            if (kind == "scroll" || kind == "wait_ms" || kind == "wait_ui_change") {
                continue;
            }
            if (kind == "click_element") {
                bool stepRisky = contains_risky_keyword_native(st.get("label").as_string());
                std::string elLabel;
                if (st.has("element_id")) {
                    auto it = g_cached_elements.find(static_cast<int>(st.get("element_id").as_int(0)));
                    if (it != g_cached_elements.end()) {
                        elLabel = !it->second.name.empty() ? it->second.name : it->second.automation_id;
                        if (contains_risky_keyword_native(it->second.name) ||
                            contains_risky_keyword_native(it->second.automation_id)) {
                            stepRisky = true;
                        }
                    }
                }
                if (stepRisky) {
                    std::wstring detail = elLabel.empty() ? L"点击高风险控件" : (L"点击控件 [" + display_name(elLabel).substr(0, 40) + L"]");
                    addRisk(idx, detail);
                }
            } else if (kind == "click") {
                bool stepRisky = contains_risky_keyword_native(st.get("label").as_string());
                std::string hitName;
                if (stepTarget && is_hwnd_bound(stepTarget)) {
                    RECT wr{};
                    if (GetWindowRect(stepTarget, &wr)) {
                        int sx = st.has("rel_x") ? (wr.left + static_cast<int>(st.get("rel_x").as_int())) : static_cast<int>(st.get("x").as_int());
                        int sy = st.has("rel_y") ? (wr.top + static_cast<int>(st.get("rel_y").as_int())) : static_cast<int>(st.get("y").as_int());
                        if (point_hits_risky_cached_element(stepTarget, sx, sy, &hitName)) {
                            stepRisky = true;
                        }
                    }
                }
                if (stepRisky) {
                    std::wstring detail = hitName.empty() ? L"坐标点击高风险区域" : (L"坐标命中 [" + display_name(hitName).substr(0, 40) + L"]");
                    addRisk(idx, detail);
                }
            } else if (kind == "type_text") {
                bool stepRisky = contains_risky_keyword_native(st.get("label").as_string());
                std::string elLabel;
                if (st.has("element_id")) {
                    auto it = g_cached_elements.find(static_cast<int>(st.get("element_id").as_int(0)));
                    if (it != g_cached_elements.end()) {
                        elLabel = !it->second.name.empty() ? it->second.name : it->second.automation_id;
                        if (contains_risky_keyword_native(it->second.name) ||
                            contains_risky_keyword_native(it->second.automation_id)) {
                            stepRisky = true;
                        }
                    }
                }
                const std::string txt = st.get("text").as_string();
                const bool hasNl = (txt.find('\n') != std::string::npos || txt.find('\r') != std::string::npos);
                if (!stepRisky && (hasNl || st.get("clear_first").as_bool(false))) {
                    std::string focusedName;
                    if (is_focused_element_risky_native(stepTarget, &focusedName)) {
                        stepRisky = true;
                        elLabel = focusedName;
                    }
                }
                if (stepRisky) {
                    std::wstring detail = elLabel.empty() ? L"向高风险目标输入文本" : (L"输入至 [" + display_name(elLabel).substr(0, 40) + L"]");
                    addRisk(idx, detail);
                }
            } else if (kind == "hotkey") {
                const auto& keysArr = st.get("keys").as_array();
                std::vector<std::string> keysVec;
                for (const auto& kv : keysArr) keysVec.push_back(kv.as_string());
                if (is_risky_hotkey_native(keysArr)) {
                    std::string combo;
                    for (size_t k = 0; k < keysVec.size(); ++k) {
                        if (k) combo += "+";
                        combo += keysVec[k];
                    }
                    addRisk(idx, L"高危快捷键 [" + display_name(combo).substr(0, 32) + L"]");
                } else if (is_activation_hotkey_native(keysVec)) {
                    std::string focusedName;
                    if (is_focused_element_risky_native(stepTarget, &focusedName)) {
                        addRisk(idx, L"按键触发 [" + display_name(focusedName).substr(0, 40) + L"]");
                    }
                }
            } else {
                return false;
            }
        }
        if (!isHighRisk) {
            return true;
        }
        title = L"麦米桌面操控 · 高风险操作确认";
        msg = L"检测到高风险桌面操作，已执行的部分不会自动撤销：\n";
        for (const auto& rl : riskLines) msg += rl + L"\n";
        msg += L"可随时移动鼠标或连按两次 Esc 立即接管。";
    } else {
        return false;
    }
    msg += L"\n本次所选窗口";
    for (const auto& bw : g_bound_windows)
        msg += L"\n  " + display_name(bw.process) + L"   " + display_name(bw.title).substr(0, 70);
    msg += L"\n\n是否仅允许本次请求？默认拒绝，20 秒后失效。";
    const bool ok = timed_approval(msg, title);
    if (cmd == "act_batch" && ok) g_batch_risk_approved = true;
    return ok;
}

jmin::Value cmd_confirm(const jmin::Value&) {
    // High-risk consent is enforced directly inside request_local_consent("act_batch")
    // and bound to the exact batch payload; standalone confirm never grants authority.
    return jmin::Object{{"ok", false}, {"error", "CONFIRM_BOUND_TO_BATCH"}};
}

jmin::Value cmd_stop(const jmin::Value&) {
    g_executing_batch.store(false);
    g_batch_risk_approved = false;
    g_expires = 0;
    g_selected.clear();
    g_bound_windows.clear();
    g_cached_elements.clear();
    g_cached_win_hwnd = nullptr;
    g_cached_win_rect = RECT{};
    g_inspected_at = 0;
    g_last_ui_hash = 0;
    {
        std::lock_guard<std::mutex> lk(g_overlay_mu);
        g_overlay = OverlayState{};
    }
    post_overlay_redraw();
    clear_interrupt();
    return jmin::Object{{"ok", true}, {"unbound", true}};
}

jmin::Value cmd_status() {
    return jmin::Object{
        {"ok", true},
        {"engine", "maimi-pilot-engine"},
        {"version", "1.1.0-local.5"},
        {"consent_policy", "local-task-v2"},
        {"bound_count", static_cast<int64_t>(g_bound_windows.size())},
        {"interrupted", g_interrupted.load()},
        {"interrupt_reason", get_interrupt_reason()},
        {"bound_windows", jmin::Array{}},
        {"cached_elements", static_cast<int64_t>(g_cached_elements.size())},
        {"overlay_ready", g_overlay_hwnd.load() != nullptr},
        {"hooks_ready", (g_kb_hook.load() != nullptr && g_mouse_hook.load() != nullptr)}
    };
}

}  // namespace

int main() {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    Gdiplus::GdiplusStartupInput gdipIn;
    ULONG_PTR gdipToken = 0;
    Gdiplus::GdiplusStartup(&gdipToken, &gdipIn, nullptr);

    CoCreateInstance(CLSID_CUIAutomation, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&g_uia));

    std::promise<void> overlay_ready_p;
    std::promise<void> hooks_ready_p;
    auto overlay_ready_f = overlay_ready_p.get_future();
    auto hooks_ready_f = hooks_ready_p.get_future();

    std::thread ui_thread(overlay_thread_main, std::move(overlay_ready_p));
    std::thread hook_thread(hook_thread_main, std::move(hooks_ready_p));
    overlay_ready_f.wait_for(std::chrono::milliseconds(1500));
    hooks_ready_f.wait_for(std::chrono::milliseconds(1500));

    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    std::string line;
    while (std::getline(std::cin, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;

        jmin::Value reply;
        std::string req_id;
        try {
            jmin::Value req = jmin::parse(line);
            req_id = req.get("id").as_string();
            std::string cmd = req.get("cmd").as_string();
            if (g_expires && GetTickCount64() >= g_expires) cmd_stop(req);
            if (cmd == "ping" || cmd == "status") reply = cmd_status();
            else if ((cmd == "inspect_ui" ||
                      cmd == "capture" || cmd == "act_batch" || cmd == "highlight") &&
                     !request_local_consent(cmd, req)) {
                reply = jmin::Object{{"ok", false}, {"error", "USER_DENIED"}};
            }
            else if (cmd == "list_windows") reply = cmd_list_windows();
            else if (cmd == "bind_windows") reply = cmd_bind_windows(req);
            else if (cmd == "inspect_ui") reply = cmd_inspect_ui(req);
            else if (cmd == "capture") reply = cmd_capture(req);
            else if (cmd == "act_batch") reply = cmd_act_batch(req);
            else if (cmd == "highlight") reply = cmd_highlight(req);
            else if (cmd == "confirm") reply = cmd_confirm(req);
            else if (cmd == "stop") reply = cmd_stop(req);
            else if (cmd == "quit") {
                cmd_stop(req);
                reply = jmin::Object{{"ok", true}, {"bye", true}};
                if (!req_id.empty()) std::get<jmin::Object>(reply.data)["id"] = req_id;
                std::string out = jmin::dump(reply);
                std::fwrite(out.data(), 1, out.size(), stdout);
                std::fputc('\n', stdout);
                std::fflush(stdout);
                break;
            } else {
                reply = jmin::Object{{"ok", false}, {"error", "UNKNOWN_CMD"}};
            }
        } catch (const std::exception& ex) {
            reply = jmin::Object{{"ok", false}, {"error", "BAD_REQUEST"}, {"message", ex.what()}};
        }

        if (!req_id.empty() && reply.is_object()) {
            std::get<jmin::Object>(reply.data)["id"] = req_id;
        }
        std::string out = jmin::dump(reply);
        std::fwrite(out.data(), 1, out.size(), stdout);
        std::fputc('\n', stdout);
        std::fflush(stdout);
    }

    if (HWND ov = g_overlay_hwnd.load()) {
        PostMessageW(ov, WM_APP_SHUTDOWN, 0, 0);
    } else if (DWORD otid = g_overlay_thread_id.load()) {
        PostThreadMessageW(otid, WM_QUIT, 0, 0);
    }
    for (int i = 0; i < 10; ++i) {
        DWORD htid = g_hook_thread_id.load();
        if (!htid) break;
        if (PostThreadMessageW(htid, WM_QUIT, 0, 0)) break;
        Sleep(10);
    }
    if (hook_thread.joinable()) hook_thread.join();
    if (ui_thread.joinable()) ui_thread.join();
    if (g_uia) { g_uia->Release(); g_uia = nullptr; }
    Gdiplus::GdiplusShutdown(gdipToken);
    CoUninitialize();
    return 0;
}
