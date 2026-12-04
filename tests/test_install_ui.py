"""Offline tests for installer_ui.py and install.py (--demo, --plain, rich PTY)."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

PLUGIN, SP = sys.argv[1], sys.argv[2]
ROOT = os.path.dirname(PLUGIN)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests", "probe"))

import installer_ui as tui  # noqa: E402
from modules import MODULES  # noqa: E402
import vt_screen  # noqa: E402

ok = True


def check(name: str, cond: bool, got: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(got)[-600:]}"))


# ── 1. Pure text/width/wrap/truncate/pad functions ──

check("width: ASCII, Cyrillic=1, CJK=2, emoji=2, VS16=2, ANSI=0",
      tui.width("") == 0
      and tui.width("hello") == 5
      and tui.width("Привет") == 6
      and tui.width("中") == 2
      and tui.width("🚀") == 2
      and tui.width("⚠️") == 2
      and tui.width("\x1b[38;2;66;133;244mabc\x1b[0m") == 3,
      (tui.width("Привет"), tui.width("中"), tui.width("🚀"), tui.width("⚠️"),
       tui.width("\x1b[38;2;66;133;244mabc\x1b[0m")))

tr1 = tui.truncate("Hello world, this is long", 10)
tr2 = tui.truncate("\x1b[1m\x1b[38;2;1;2;3mHello world\x1b[0m", 8)
tr3 = tui.truncate("Привет мир", 7)
check("truncate: adds ellipsis, respects width, preserves and closes ANSI",
      tr1.endswith("…") and tui.width(tr1) <= 10
      and tr2.startswith("\x1b[1m") and tr2.endswith("…\x1b[0m") and tui.width(tr2) <= 8
      and tr3.endswith("…") and tui.width(tr3) <= 7,
      (tr1, repr(tr2), tr3))

p_short = tui.pad("hi", 6)
p_long = tui.pad("hello world", 6)
p_cjk = tui.pad("中a", 5)
check("pad: exact cell width for short, long, and wide strings",
      tui.width(p_short) == 6 and p_short == "hi    "
      and tui.width(p_long) == 6 and p_long.endswith("…")
      and tui.width(p_cjk) == 5,
      (repr(p_short), repr(p_long), repr(p_cjk)))

wrapped = tui.wrap("one two supercalifragilisticexpialidocious three four", 10)
check("wrap: wraps by width, splits long words, no line wider than w",
      len(wrapped) >= 4 and all(tui.width(ln) <= 10 for ln in wrapped)
      and "supercalif" in wrapped,
      wrapped)

# ── 2. Key parsing & incomplete ──

check("parse_keys: CSI and SS3 arrows + modified arrow",
      tui.parse_keys("\x1b[A\x1b[B\x1b[C\x1b[D") == ["up", "down", "right", "left"]
      and tui.parse_keys("\x1bOA\x1bOB\x1bOC\x1bOD") == ["up", "down", "right", "left"]
      and tui.parse_keys("\x1b[1;5A") == ["up"],
      (tui.parse_keys("\x1b[A\x1b[B\x1b[C\x1b[D"), tui.parse_keys("\x1bOA"), tui.parse_keys("\x1b[1;5A")))

check("parse_keys: home/end/pgup/pgdn/delete tilde and CSI forms",
      tui.parse_keys("\x1b[1~\x1b[7~\x1b[4~\x1b[8~\x1b[5~\x1b[6~\x1b[3~\x1b[H\x1b[F")
      == ["home", "home", "end", "end", "pgup", "pgdn", "delete", "home", "end"],
      tui.parse_keys("\x1b[1~\x1b[7~\x1b[4~\x1b[8~\x1b[5~\x1b[6~\x1b[3~\x1b[H\x1b[F"))

check("parse_keys: enter (CR/LF/CRLF), space, backspace, ctrl-c, esc, alt-x, unknown CSI dropped",
      tui.parse_keys("\r") == ["enter"]
      and tui.parse_keys("\n") == ["enter"]
      and tui.parse_keys("\r\n") == ["enter"]
      and tui.parse_keys(" ") == ["space"]
      and tui.parse_keys("\x7f") == ["backspace"]
      and tui.parse_keys("\x03") == ["ctrl-c"]
      and tui.parse_keys("\x1b") == ["esc"]
      and tui.parse_keys("\x1bx") == ["alt-x"]
      and tui.parse_keys("\x1b[999~a\x1b[?1;2cb") == ["a", "b"],
      (tui.parse_keys("\r\n"), tui.parse_keys("\x1bx"), tui.parse_keys("\x1b[999~a\x1b[?1;2cb")))

check("incomplete: detects partial vs complete escape sequences",
      tui.incomplete("\x1b[") is True
      and tui.incomplete("\x1b[A") is False
      and tui.incomplete("\x1b") is True
      and tui.incomplete("\x1bO") is True
      and tui.incomplete("\x1bOA") is False,
      (tui.incomplete("\x1b["), tui.incomplete("\x1b[A")))

# ── 3. detect() matrix ──

d_tty = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=True, plain=False, encoding="utf-8", windows=False)
d_dumb = tui.detect(env={"TERM": "dumb"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_claude = tui.detect(env={"TERM": "xterm", "CLAUDECODE": "1"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_agy = tui.detect(env={"TERM": "xterm-256color", "ANTIGRAVITY_AGENT": "1"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_ci = tui.detect(env={"TERM": "xterm", "CI": "1"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_notty = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=False, encoding="utf-8", windows=False)
d_plain = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=True, plain=True, encoding="utf-8", windows=False)
d_nostdin = tui.detect(env={"TERM": "xterm"}, stdin_tty=False, stdout_tty=True, encoding="utf-8", windows=False)
d_nocolor = tui.detect(env={"TERM": "xterm-256color", "NO_COLOR": "1"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_tc = tui.detect(env={"TERM": "xterm", "COLORTERM": "truecolor"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_256 = tui.detect(env={"TERM": "xterm-256color"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_16 = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_cp1251 = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=True, encoding="cp1251", windows=False)
d_win_novt = tui.detect(env={"TERM": "xterm"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=True, vt=lambda: False)
d_force_p = tui.detect(env={"TERM": "xterm", "AGP_INSTALL_UI": "plain"}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=False)
d_force_r = tui.detect(env={"TERM": "dumb", "AGP_INSTALL_UI": "rich"}, stdin_tty=False, stdout_tty=False, encoding="utf-8", windows=False)

check("detect: TTY+TTY+xterm -> rich interactive",
      d_tty.rich and d_tty.interactive and d_tty.color == "16", d_tty)
check("detect: TERM=dumb / CLAUDECODE / CI / stdout not TTY / plain=True -> plain",
      not d_dumb.rich and not d_claude.rich and not d_ci.rich and not d_notty.rich and not d_plain.rich,
      (d_dumb, d_claude, d_ci, d_notty, d_plain))
check("detect: an Antigravity CLI agent's command (ANTIGRAVITY_AGENT=1) -> plain, never a menu",
      not d_agy.rich and not d_agy.interactive and d_agy.reason == "ANTIGRAVITY_AGENT", d_agy)
_env = dict(os.environ)
os.environ.update(TERM="xterm-256color", ANTIGRAVITY_AGENT="1")
for _v in ("CLAUDECODE", "CI"):
    os.environ.pop(_v, None)
import install as _inst
_inst_tty = (sys.stdin.isatty, sys.stdout.isatty)
sys.stdin.isatty = sys.stdout.isatty = lambda: True  # type: ignore
try:
    check("install.interactive_terminal(): no menu under ANTIGRAVITY_AGENT=1", _inst.interactive_terminal() is False)
finally:
    sys.stdin.isatty, sys.stdout.isatty = _inst_tty  # type: ignore
    os.environ.clear(); os.environ.update(_env)
# ── the installer's language: the system's, unless chosen ──
import install as _li
L = _li.lang_of_system
_bad_plist = os.path.join(SP, "bad.plist"); open(_bad_plist, "wb").write(b"not a plist")
_none = lambda: None
check("language: macOS ru-RU with an empty LANG -> ru", L("darwin", {}, apple=lambda: ["ru-RU", "en-US"]) == "ru")
check("language: macOS en-US beats LANG=ru_RU.UTF-8", L("darwin", {"LANG": "ru_RU.UTF-8"}, apple=lambda: ["en-US"]) == "en")
check("language: Linux LC_ALL=en_US beats LANG=ru_RU", L("linux", {"LC_ALL": "en_US", "LANG": "ru_RU"}) == "en")
check("language: LANGUAGE=ru:en -> ru", L("linux", {"LANGUAGE": "ru:en", "LANG": "en_US.UTF-8"}) == "ru")
check("language: C / POSIX don't count -> English", L("linux", {"LC_ALL": "C", "LANG": "POSIX"}, getlocale=lambda: "") == "en"
      and L("linux", {"LC_ALL": "C", "LANG": "ru_RU.UTF-8"}) == "ru")
check("language: a broken or missing plist doesn't fail, the environment decides",
      _li.apple_languages(_bad_plist) == [] and _li.apple_languages(os.path.join(SP, "none.plist")) == []
      and L("darwin", {"LANG": "ru_RU.UTF-8"}, apple=lambda: _li.apple_languages(_bad_plist)) == "ru"
      and L("darwin", {}, apple=lambda: 1 / 0, getlocale=lambda: "") == "en")
check("language: Windows UI language 0x419 -> ru, 0x409 -> en, Russian_Russia locale -> ru",
      L("win32", {}, win=lambda: 0x0419) == "ru" and L("win32", {"LANG": "ru_RU"}, win=lambda: 0x0409) == "en"
      and L("win32", {}, win=_none, getlocale=lambda: "Russian_Russia") == "ru")
check("language: --lang and the saved explicit choice beat the system",
      _li.pick_language("en", "ru", platform="darwin", env={}, apple=lambda: ["ru-RU"]) == "en"
      and _li.pick_language(None, "en", platform="darwin", env={}, apple=lambda: ["ru-RU"]) == "en"
      and _li.pick_language(None, None, platform="darwin", env={}, apple=lambda: ["ru-RU"]) == "ru")
check("detect: stdin not TTY -> rich without interactive",
      d_nostdin.rich and not d_nostdin.interactive, d_nostdin)
check("detect: NO_COLOR=1 -> rich with color=None",
      d_nocolor.rich and d_nocolor.color is None, d_nocolor)
check("detect: color depths truecolor / 256 / 16",
      d_tc.color == "truecolor" and d_256.color == "256" and d_16.color == "16",
      (d_tc.color, d_256.color, d_16.color))
d_winvt = tui.detect(env={}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=True, vt=lambda: True,
                    win_build=22631)
d_winold = tui.detect(env={}, stdin_tty=True, stdout_tty=True, encoding="utf-8", windows=True, vt=lambda: True,
                      win_build=10586)
check("detect: a Windows console in VT mode (no TERM) -> truecolor from build 14931 (Windows 10 1703), 16 before",
      d_winvt.color == "truecolor" and d_winold.color == "16", (d_winvt.color, d_winold.color))
check("detect: Apple Terminal -> truecolor on macOS 26+, 256 before; tmux and iTerm2/VS Code/Ghostty by TERM_PROGRAM",
      tui.color_depth({"TERM": "xterm-256color", "TERM_PROGRAM": "Apple_Terminal"}, mac=26) == "truecolor"
      and tui.color_depth({"TERM": "xterm-256color", "TERM_PROGRAM": "Apple_Terminal"}, mac=15) == "256"
      and tui.color_depth({"TERM": "tmux-256color", "TERM_PROGRAM": "tmux"}, mac=26) == "256"
      and all(tui.color_depth({"TERM": "xterm-256color", "TERM_PROGRAM": a}, mac=0) == "truecolor"
              for a in ("iTerm.app", "vscode", "ghostty")))
_ramp = [tui.gradient_at(tui.GRADIENT, i / 40) for i in range(41)]
_jumps = [sum(abs(x - y) for x, y in zip(a, b)) for a, b in zip(_ramp, _ramp[1:])]
check("gradient: passes through its stops, no step on a 41-cell line bigger than 3× the average (no kink, no band)",
      _ramp[0] == tui.GRADIENT[0] and _ramp[20] == tui.GRADIENT[1] and _ramp[-1] == tui.GRADIENT[-1]
      and max(_jumps) <= 3 * (sum(_jumps) / len(_jumps)), (max(_jumps), sum(_jumps) / len(_jumps)))
_g256 = tui.Style("256").gradient("███ ███ ███", span=11)
_codes = re.findall(r"\x1b\[38;5;(\d+)m", _g256)
check("gradient at 256 colours: one colour per glyph (steps fall between letters), still changing along the line",
      len(_codes) == 9 and len(set(_codes[0:3])) == 1 and len(set(_codes[3:6])) == 1 and len(set(_codes[6:9])) == 1
      and _codes[0] != _codes[8], _codes)

check("detect: cp1251 -> plain; windows without VT -> plain",
      not d_cp1251.rich and not d_win_novt.rich, (d_cp1251, d_win_novt))
check("detect: AGP_INSTALL_UI=plain/rich overrides",
      not d_force_p.rich and d_force_r.rich and not d_force_r.interactive, (d_force_p, d_force_r))

# ── 4. Color degradation ──

c_tc = tui.fg(tui.BLUE, "truecolor")
c_256 = tui.fg(tui.BLUE, "256")
m_256 = re.search(r"\x1b\[38;5;(\d+)m", c_256)
c16_codes = []
for sample in (tui.BLUE, tui.VIOLET, tui.ROSE, tui.GREEN, tui.AMBER, tui.RED, (0, 0, 0), (255, 255, 255)):
    m = re.match(r"^\x1b\[(\d+)m$", tui.fg(sample, "16"))
    c16_codes.append(int(m.group(1)) if m else -1)
valid_16 = set(range(31, 37)) | set(range(91, 97))
check("fg: truecolor (38;2;), 256 (38;5;16..255), 16 (31..36|91..96), None -> empty",
      "38;2;" in c_tc
      and m_256 is not None and 16 <= int(m_256.group(1)) <= 255
      and all(c in valid_16 for c in c16_codes)
      and tui.fg(tui.BLUE, None) == "",
      (repr(c_tc), repr(c_256), c16_codes))

# ── 5. SelectState + render_select ──

items = [
    tui.Item("core", "Core", "Core summary", "Core details", "required", locked=True, group="g1"),
    tui.Item("alpha", "Alpha", "Alpha summary", "Alpha details", "100 tokens", group="g1"),
    tui.Item("beta", "Beta", "Beta summary", "Beta details", "200 tokens", group="g2"),
    tui.Item("gamma", "Gamma", "Gamma summary", "Gamma details", "300 tokens", group="g2"),
    tui.Item("delta", "Delta", "Delta summary", "Delta details", "400 tokens", group="g2"),
    tui.Item("eps", "Epsilon", "Epsilon summary", "Epsilon details", "500 tokens", group="g2"),
    tui.Item("zeta", "Zeta", "Zeta summary", "Zeta details", "600 tokens", group="g2"),
    tui.Item("blocked", "Blocked", "Blocked summary", "Blocked details", "outside",
             unavailable="no tool", blocked=True, group="g3"),
]

st = tui.SelectState(items, ["core", "alpha"])
st.key("space")  # cursor at 0 (core, locked)
core_locked_ok = st.message == "locked" and "core" in st.chosen
st.key("down")   # cursor at 1 (alpha)
st.key("space")  # toggle alpha off
alpha_off_ok = "alpha" not in st.chosen
st.key("end")    # cursor at last (blocked)
st.key("space")  # try enable blocked
blocked_ok = st.message == "cant" and "blocked" not in st.chosen
st.key("a")      # all non-blocked
all_ok = "alpha" in st.chosen and "beta" in st.chosen and "blocked" not in st.chosen
st.key("n")      # required only
req_ok = st.chosen == {"core"}
st.key("enter")
enter_ok = st.done == "ok"
st_cancel = tui.SelectState(items, ["core"])
st_cancel.key("esc")
esc_ok = st_cancel.done == "cancel"

check("SelectState: down/space/a/n/enter/esc, locked stays, blocked stays off",
      core_locked_ok and alpha_off_ok and blocked_ok and all_ok and req_ok and enter_ok and esc_ok,
      (core_locked_ok, alpha_off_ok, blocked_ok, all_ok, req_ok, enter_ok, esc_ok))

style_tc = tui.Style("truecolor")
lines_compact = tui.render_select(tui.SelectState(items, ["core"]), 50, 12, style_tc, "en", "Pick", tui.ICONS_UNI)
lines_wide = tui.render_select(tui.SelectState(items, ["core"]), 100, 20, style_tc, "en", "Pick", tui.ICONS_UNI)
check("render_select: fits within cols and rows for 50x12 (compact) and 100x20",
      len(lines_compact) < 12 and all(tui.width(ln) < 50 for ln in lines_compact)
      and len(lines_wide) < 20 and all(tui.width(ln) < 100 for ln in lines_wide),
      (len(lines_compact), max(tui.width(ln) for ln in lines_compact),
       len(lines_wide), max(tui.width(ln) for ln in lines_wide)))

st_scroll = tui.SelectState(items, ["core"])
st_scroll.key("end")  # move to bottom (Blocked)
lines_scroll = tui.render_select(st_scroll, 60, 12, style_tc, "en", "Pick", tui.ICONS_UNI)
plain_scroll = [tui.strip_ansi(ln) for ln in lines_scroll]
check("render_select: bottom cursor visible with scroll indicator",
      any("Blocked" in ln for ln in plain_scroll) and any("↑" in ln or "↓" in ln for ln in plain_scroll),
      plain_scroll)

# ── 6. Style(None) / Style(..., off=True) and UI plain / fail_over ──

s_none = tui.Style(None)
s_off = tui.Style("truecolor", off=True)
check("Style(None) and Style(..., off=True): no color/off ESC",
      "\x1b" not in s_none.paint("hello", tui.BLUE)
      and "\x1b" not in s_none.gradient("hello")
      and "\x1b" not in s_off.paint("hello", tui.BLUE, bold=True, dim=True)
      and "\x1b" not in s_off.gradient("hello", bold=True),
      (repr(s_none.paint("hello", tui.BLUE)), repr(s_off.paint("hello", tui.BLUE, bold=True))))

buf_plain = io.StringIO()
ui_plain = tui.UI(tui.Caps("plain"), out=buf_plain, lang="en")
ui_plain.banner("0.30.1", "tagline", "subtitle")
ui_plain.rows([("ok", "Git", "ready"), ("warn", "LSP", "missing")])
for kind in ("ok", "warn", "fail"):
    with ui_plain.step(f"step {kind}") as sp:
        getattr(sp, kind)(f"detail {kind}")
ui_plain.box("Done", [("Where", "/tmp/x"), "Next line"], "ok")
plain_out = buf_plain.getvalue()
check("UI plain mode: banner/rows/step(ok/warn/fail)/box produce no ESC",
      "\x1b" not in plain_out and "Antigravity Plus 0.30.1" in plain_out
      and "[ok] step ok" in plain_out and "[!!] step warn" in plain_out and "[xx] step fail" in plain_out
      and "Done" in plain_out,
      plain_out[-400:])

buf_fail = io.StringIO()
ui_fail = tui.UI(tui.Caps("rich", "16", False, True), out=buf_fail, lang="en")
ui_fail._rows_rich = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
ui_fail.rows([("ok", "FallbackRow", "works")])
fail_out = buf_fail.getvalue()
check("UI fail_over: exception in _rows_rich switches to plain and prints row",
      not ui_fail.rich and "FallbackRow" in fail_out and "plain mode" in fail_out,
      (ui_fail.rich, fail_out))

# ── 7. cp1251 encoding safety ──

cp_ok = True
cp_err = ""
for caps in (tui.Caps("plain", None, False, False), tui.Caps("rich", "16", False, True)):
    raw_cp = io.BytesIO()
    wrap_cp = io.TextIOWrapper(raw_cp, encoding="cp1251", errors="strict", write_through=True)
    ui_cp = tui.UI(caps, out=wrap_cp, lang="ru")
    try:
        ui_cp.banner("0.30.1", "Установка 🚀", "Подзаголовок ⚠️")
        ui_cp.rows([("ok", "Модуль", "✔ готово → путь")])
        with ui_cp.step("Проверка ⠋") as sp:
            sp.ok("готово")
        ui_cp.box("Итог", [("Куда", "~/dir"), "Строка с эмодзи 🚀"], "ok")
    except UnicodeEncodeError as e:
        cp_ok = False
        cp_err = repr(e)
check("UI over cp1251 TextIOWrapper (plain and rich): no UnicodeEncodeError", cp_ok, cp_err)

# ── 8. install.py --demo --plain and captured --demo ──

demo_env = dict(os.environ, AGP_DEMO_FAST="1")
r_dp = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "--demo", "--plain", "--lang", "en"],
                      capture_output=True, text=True, encoding="utf-8", errors="replace", env=demo_env, timeout=60)
r_dc = subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), "--demo", "--lang", "en"],
                      capture_output=True, text=True, encoding="utf-8", errors="replace", env=demo_env, timeout=60)
check("install.py --demo --plain and captured --demo: exit 0, no ESC, header & summary",
      r_dp.returncode == 0 and "\x1b" not in r_dp.stdout + r_dp.stderr
      and "Antigravity Plus" in r_dp.stdout and "installed" in r_dp.stdout
      and r_dc.returncode == 0 and "\x1b" not in r_dc.stdout + r_dc.stderr
      and "Antigravity Plus" in r_dc.stdout and "installed" in r_dc.stdout,
      (r_dp.returncode, r_dp.stdout[-300:], r_dc.returncode, r_dc.stdout[-300:]))

# ── 9. POSIX PTY tests ──

if os.name == "nt":
    check("POSIX PTY tests: skipped on Windows", True)
else:
    import fcntl
    import pty
    import select
    import struct
    import termios

    def run_pty(args, key_seq, cols=100, rows=30, wait_for="Which modules to install", extra_env=None):
        master, slave = pty.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CI", "ANTIGRAVITY_AGENT")}
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["AGP_DEMO_FAST"] = "1"
        if extra_env:
            env.update(extra_env)
        proc = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "install.py"), *args],
            stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True,
        )
        chunks: list = []
        sent = False
        deadline = time.time() + 45
        try:
            while time.time() < deadline:
                rlist, _, _ = select.select([master], [], [], 0.05)
                if rlist:
                    try:
                        data = os.read(master, 65536)
                        if data:
                            chunks.append(data)
                    except OSError:
                        break
                if not sent and wait_for.encode("utf-8") in b"".join(chunks):
                    for k in key_seq:
                        os.write(master, k)
                        time.sleep(0.08)
                    sent = True
                if proc.poll() is not None:
                    while True:
                        r2, _, _ = select.select([master], [], [], 0.05)
                        if not r2:
                            break
                        try:
                            data = os.read(master, 65536)
                            if not data:
                                break
                            chunks.append(data)
                        except OSError:
                            break
                    break
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            attrs = termios.tcgetattr(slave)
        finally:
            os.close(master)
            os.close(slave)
        raw = b"".join(chunks)
        text = raw.decode("utf-8", errors="replace")
        scr = vt_screen.Screen(cols, rows)
        scr.feed(text)
        return proc.returncode, raw, text, scr.lines(), attrs

    # 9a. --demo --lang en with down, space, enter
    rc_d, raw_d, txt_d, lines_d, attrs_d = run_pty(["--demo", "--lang", "en"], [b"\x1b[B", b" ", b"\r"])
    joined_d = "\n".join(lines_d)
    before_sim_fail = joined_d.split("Demo: a failing step")[0]
    picked_d = f"{len(MODULES) - 1} of {len(MODULES)} chosen"  # every module but the one toggled off
    check(f"PTY --demo (down, space, enter): exit 0, {picked_d}, box, no Traceback, cursor restored",
          rc_d == 0
          and picked_d in joined_d
          and "Demo: a failing step" in joined_d
          and "╰" in joined_d
          and "Traceback" not in joined_d
          and not any("space toggle" in ln for ln in lines_d)  # the picker collapsed to one line
          and any(ln.startswith(" ◆ Installing") for ln in lines_d)
          and b"\x1b[?25h" in raw_d[-128:],
          (rc_d, b"\x1b[?25h" in raw_d[-128:], lines_d[-15:]))

    # 9b. --demo --lang en with q -> Cancelled
    rc_q, _raw_q, _txt_q, lines_q, _attrs_q = run_pty(["--demo", "--lang", "en"], [b"q"])
    joined_q = "\n".join(lines_q)
    check("PTY --demo (q): Cancelled — nothing changed, exit 0",
          rc_q == 0 and "Cancelled — nothing changed" in joined_q,
          (rc_q, lines_q[-10:]))

    # 9b2. SIGTERM in the middle of the steps: exit 128+15, cursor shown, terminal mode back
    import signal as _signal
    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CI", "ANTIGRAVITY_AGENT", "AGP_DEMO_FAST")}
    env.update(TERM="xterm-256color")
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "install.py"), "--demo", "--lang", "en"],
                            stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
    buf, answered = b"", False
    deadline = time.time() + 30
    while time.time() < deadline and proc.poll() is None:
        if select.select([master], [], [], 0.05)[0]:
            buf += os.read(master, 65536)
        if b"Which modules to install" in buf and not answered:
            os.write(master, b"\r")
            answered = True
        if b"Installing" in buf:
            time.sleep(0.5)
            proc.send_signal(_signal.SIGTERM)
            break
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    while select.select([master], [], [], 0.1)[0]:
        try:
            more = os.read(master, 65536)
        except OSError:
            break
        if not more:
            break
        buf += more
    attrs_t = termios.tcgetattr(slave)
    os.close(master); os.close(slave)
    check("PTY SIGTERM during the steps: exit 143, cursor shown, echo and line mode back",
          proc.returncode in (143, -15) and buf.rstrip().endswith(b"\x1b[?25h") and attrs_t[3] & termios.ECHO
          and attrs_t[3] & termios.ICANON, (proc.returncode, buf[-80:]))

    # 9c. --choose --lang en real install in temp HOME + termios restored
    home = os.path.expanduser("~")
    dest = os.path.join(home, ".gemini", "config", "plugins", "antigravity-plus")
    choice_path = os.path.join(home, ".gemini", "antigravity-plus", "modules.json")
    if os.path.exists(dest):
        shutil.rmtree(dest, ignore_errors=True)
    if os.path.exists(choice_path):
        os.remove(choice_path)
    rc_c, _raw_c, _txt_c, lines_c, attrs_c = run_pty(["--choose", "--lang", "en"], [b"\x1b[B", b" ", b"\r"])
    saved_choice = json.load(open(choice_path, encoding="utf-8")) if os.path.isfile(choice_path) else {}
    echo_on = bool(attrs_c[3] & termios.ECHO)
    icanon_on = bool(attrs_c[3] & termios.ICANON)
    check("PTY --choose (down, space, enter): installs without quality, exit 0, ECHO & ICANON restored",
          rc_c == 0
          and "quality" not in (saved_choice.get("installed") or [])
          and "core" in (saved_choice.get("installed") or [])
          and echo_on and icanon_on,
          (rc_c, saved_choice.get("installed"), echo_on, icanon_on, lines_c[-10:]))

    # 9d. --modules core,browser --lang en with AGP_BROWSER_NO_ENSURE=0 -> asks, "n" -> todo + hub stopped
    settings_dir = os.path.join(home, ".gemini", "antigravity-plus")
    settings_path = os.path.join(settings_dir, "settings.json")
    os.makedirs(settings_dir, exist_ok=True)
    try:
        with open(settings_path, encoding="utf-8") as sf:
            cfg = json.load(sf)
        if not isinstance(cfg, dict):
            cfg = {}
    except (OSError, ValueError):
        cfg = {}
    bh = dict(cfg.get("browserHub") or {}) if isinstance(cfg.get("browserHub"), dict) else {}
    bh["port"] = 0
    cfg["browserHub"] = bh
    with open(settings_path, "w", encoding="utf-8") as sf:
        json.dump(cfg, sf)

    rc_b, _raw_b, txt_b, lines_b, _attrs_b = run_pty(
        ["--modules", "core,browser", "--lang", "en"],
        [b"n"],
        wait_for="Connect Chrome now",
        extra_env={"AGP_BROWSER_NO_ENSURE": "0", "AGP_INSTALL_DOCTOR": "off"},
    )
    joined_b = "\n".join(lines_b)
    browser_script = os.path.join(dest, "skills", "browser", "scripts", "browser.py")
    hub_res = subprocess.run(
        [sys.executable, "-X", "utf8", browser_script, "hub", "status", "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
    )
    hub_lines = [ln for ln in (hub_res.stdout or "").splitlines() if ln.strip().startswith("{")]
    hub_json = json.loads(hub_lines[-1]) if hub_lines else {}
    check("PTY --modules core,browser (n): exit 0, question asked, todo box + Load unpacked, hub stopped",
          rc_b == 0
          and "Connect Chrome now" in txt_b
          and "extension not connected" in joined_b
          and "Load unpacked" in joined_b
          and "browser" in joined_b
          and hub_res.returncode == 0
          and hub_json.get("running") is False,
          (rc_b, "Connect Chrome now" in txt_b, hub_res.returncode, hub_json, lines_b[-15:]))

    # 9e. --modules core,browser --lang en with AGP_BROWSER_NO_ENSURE=1 -> no question, no hang
    rc_bn, _raw_bn, txt_bn, lines_bn, _attrs_bn = run_pty(
        ["--modules", "core,browser", "--lang", "en"],
        [],
        wait_for="not checked: no interactive terminal",
        extra_env={"AGP_BROWSER_NO_ENSURE": "1", "AGP_INSTALL_DOCTOR": "off"},
    )
    joined_bn = "\n".join(lines_bn)
    check("PTY --modules core,browser (AGP_BROWSER_NO_ENSURE=1): exit 0, no question, no hang",
          rc_bn == 0
          and "Connect Chrome now" not in txt_bn
          and "not checked: no interactive terminal" in joined_bn
          and "extension not connected" in joined_bn,
          (rc_bn, "Connect Chrome now" in txt_bn, lines_bn[-15:]))

# ── 10. Unit tests for install.chrome_extension (no network, no real Chrome) ──


class _FakeStep:
    def __init__(self, log: list, label: str) -> None:
        self.log = log
        self.label = label
        self.updates: list = []

    def __enter__(self) -> "_FakeStep":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def update(self, msg: str) -> None:
        self.updates.append(msg)

    def ok(self, msg: str = "") -> None:
        self.log.append((self.label, "ok", msg))

    def warn(self, msg: str = "") -> None:
        self.log.append((self.label, "warn", msg))

    def skip(self, msg: str = "") -> None:
        self.log.append((self.label, "skip", msg))


class _FakeUI:
    def __init__(self, rich: bool = True, interactive: bool = True, confirms: list | None = None) -> None:
        self.rich = rich
        self.caps = tui.Caps("rich" if rich else "plain", "16" if rich else None, interactive=interactive, unicode=True)
        self.style = tui.Style(None)
        self._confirms = list(confirms or [])
        self.steps: list = []
        self.confirm_calls: list = []
        self.notes: list = []
        self.paragraphs: list = []
        self.lines: list = []

    def step(self, label: str) -> _FakeStep:
        return _FakeStep(self.steps, label)

    def confirm(self, question: str, default: bool = False) -> bool:
        self.confirm_calls.append((question, default))
        return self._confirms.pop(0) if self._confirms else default

    def note(self, text: str, kind: str = "info") -> None:
        self.notes.append((kind, text))

    def paragraph(self, text: str, indent: int = 5, dim: bool = True) -> None:
        self.paragraphs.append((indent, dim, text))

    def line(self, s: str = "") -> None:
        self.lines.append(s)


_saved_ext = {
    "hub_get": _inst.hub_get,
    "browser_cli": _inst.browser_cli,
    "launch": _inst.launch,
    "copy_text": _inst.copy_text,
    "extension_version_of": _inst.extension_version_of,
    "extensions_page": _inst.extensions_page,
    "KeyReader": _inst.tui.KeyReader,
    "EXT_WAIT": _inst.EXT_WAIT,
    "EXT_WAIT_KNOWN": _inst.EXT_WAIT_KNOWN,
    "EXT_WAIT_SELF": _inst.EXT_WAIT_SELF,
    "restart_stale_hub": _inst.restart_stale_hub,
    "no_ensure": os.environ.get("AGP_BROWSER_NO_ENSURE"),
}
_t_en = _inst.UI_TEXT["en"]

try:
    _inst.extension_version_of = lambda _folder: "0.32.0"
    _inst.extensions_page = lambda: ("Google Chrome", "chrome://extensions", ["open", "-a", "Google Chrome", "chrome://extensions"])
    _inst.EXT_WAIT = 0.08
    _inst.EXT_WAIT_KNOWN = 0.08
    _inst.EXT_WAIT_SELF = 0.5  # a slow CI runner still gets a few looks in

    def _run_case(hub_responses: list, cli_responses: list | None = None, confirms: list | None = None,
                  keys: list | None = None, rich: bool = True, interactive: bool = True,
                  no_ensure: str | None = None, want_ver: str = "0.32.0",
                  fail_on_confirm: bool = False, launch_fn=None, restart_result: str = "", hub_fn=None):
        hub_calls: list = []
        ui_ref: list = [None]  # hub_fn(path, ui) answers from what the step has shown so far, not from a call count
        restart_calls: list = []
        _inst.restart_stale_hub = lambda v: (restart_calls.append(v), restart_result)[1]
        cli_calls: list = []
        launch_calls: list = []
        copy_calls: list = []
        key_reader_opened = [0]
        hub_iter = iter(hub_responses)
        cli_iter = iter(cli_responses or [])
        key_batches = list(keys or [])

        def fake_hub_get(path: str, timeout: float = 2.0):
            hub_calls.append(path)
            if hub_fn is not None:
                return hub_fn(path, ui_ref[0])
            return next(hub_iter, {})

        def fake_cli(*args: str, timeout: float = 20.0):
            cli_calls.append(args)
            return next(cli_iter, {})

        class FakeKeyReader:
            def __enter__(self) -> "FakeKeyReader":
                key_reader_opened[0] += 1
                return self

            def __exit__(self, *exc: object) -> bool:
                return False

            def read(self, timeout: float = 0.0) -> list:
                time.sleep(0.01)
                return key_batches.pop(0) if key_batches else []

        _inst.extension_version_of = lambda _folder: want_ver
        _inst.hub_get = fake_hub_get
        _inst.browser_cli = fake_cli
        if launch_fn is None:
            _inst.launch = lambda cmd: (launch_calls.append(cmd) or True)
        else:
            _inst.launch = lambda cmd: (launch_calls.append(cmd), launch_fn(cmd))[1]
        _inst.copy_text = lambda text: (copy_calls.append(text) or True)
        _inst.tui.KeyReader = FakeKeyReader
        if no_ensure is None:
            os.environ.pop("AGP_BROWSER_NO_ENSURE", None)
        else:
            os.environ["AGP_BROWSER_NO_ENSURE"] = no_ensure
        ui = _FakeUI(rich=rich, interactive=interactive, confirms=confirms)
        ui.restart_calls = restart_calls  # type: ignore[attr-defined]
        ui_ref[0] = ui
        if fail_on_confirm:
            orig_confirm = ui.confirm

            def _failing_confirm(question: str, default: bool = False) -> bool:
                orig_confirm(question, default=default)
                ui.rich = False
                ui.caps.mode = "plain"
                ui.caps.interactive = False
                return default

            ui.confirm = _failing_confirm  # type: ignore[method-assign]
        res = _inst.chrome_extension(ui, _t_en)
        return res, ui, hub_calls, cli_calls, launch_calls, copy_calls, key_reader_opened[0]

    # 10a. AGP_BROWSER_NO_ENSURE=1 -> skip, hub_get and browser_cli not called
    res_ne, ui_ne, hub_ne, cli_ne, _, _, _ = _run_case([], no_ensure="1")
    check("chrome_extension: AGP_BROWSER_NO_ENSURE=1 -> todo, skipped, no hub_get/browser_cli",
          res_ne == ("todo", "") and not hub_ne and not cli_ne
          and ui_ne.steps == [(_t_en["s_ext"], "skip", _t_en["ext_no_tty"])],
          (res_ne, hub_ne, cli_ne, ui_ne.steps))

    # 10b. Non-interactive terminal -> skip, hub_get and browser_cli not called
    res_nt, ui_nt, hub_nt, cli_nt, _, _, _ = _run_case([], interactive=False)
    check("chrome_extension: non-interactive -> todo, skipped, no hub_get/browser_cli",
          res_nt == ("todo", "") and not hub_nt and not cli_nt
          and ui_nt.steps == [(_t_en["s_ext"], "skip", _t_en["ext_no_tty"])],
          (res_nt, hub_nt, cli_nt, ui_nt.steps))

    # 10c. Hub not running and ensure fails -> warn, todo, hub stop IS called (started=True before ensure)
    res_ef, ui_ef, hub_ef, cli_ef, _, _, _ = _run_case(
        [None],
        [{"ok": False, "error": "port busy"}, {"ok": True}],
    )
    check("chrome_extension: ensure fails -> warn, todo, hub stop called",
          res_ef == ("todo", "")
          and hub_ef == ["/api/status"]
          and cli_ef == [("ensure",), ("hub", "stop")]
          and ui_ef.steps[-1][1] == "warn" and "port busy" in ui_ef.steps[-1][2],
          (res_ef, hub_ef, cli_ef, ui_ef.steps))

    # 10c2. Hub not running and ensure times out (returns None) -> hub stop IS still called
    res_et, ui_et, _, cli_et, _, _, _ = _run_case([None], [None, {"ok": True}])
    check("chrome_extension: ensure timeout (None) -> warn, todo, hub stop still called",
          res_et == ("todo", "") and cli_et == [("ensure",), ("hub", "stop")]
          and ui_et.steps[-1][1] == "warn",
          (res_et, cli_et, ui_et.steps))

    # 10c3. hub_get('/api/browsers') returns None (failure) vs empty list -> warn, no confirm
    res_hf, ui_hf, hub_hf, cli_hf, _, _, _ = _run_case([{"pid": 4242, "port": 8765}, None])
    check("chrome_extension: hub_get(/api/browsers) None -> warn, todo, no confirm",
          res_hf == ("todo", "")
          and hub_hf == ["/api/status", "/api/browsers"]
          and not cli_hf and not ui_hf.confirm_calls
          and ui_hf.steps[-1][1] == "warn",
          (res_hf, hub_hf, ui_hf.confirm_calls, ui_hf.steps))

    # 10d. Hub already running + local browser >= 0.32.0 -> ok, no confirm/launch/copy, hub stop NOT called
    res_ok, ui_ok, hub_ok, cli_ok, ln_ok, cp_ok, _ = _run_case([
        {"pid": 4242, "port": 8765},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
    ])
    check("chrome_extension: hub running + connected >= want -> ok, no confirm/launch/copy, no stop",
          res_ok == ("ok", "0.32.0")
          and hub_ok == ["/api/status", "/api/browsers"]
          and not cli_ok and not ui_ok.confirm_calls and not ln_ok and not cp_ok
          and ui_ok.steps[-1][1] == "ok",
          (res_ok, hub_ok, cli_ok, ui_ok.confirm_calls, ln_ok, cp_ok))

    # 10d2. Empty want (missing manifest.json) accepts any version; empty browser version -> '?'
    res_ew, ui_ew, _, _, _, _, _ = _run_case(
        [{"pid": 4242, "port": 8765}, {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": ""}]}],
        want_ver="",
    )
    check("chrome_extension: empty want accepts any connected; empty browser version -> '?'",
          res_ew == ("ok", "?") and ui_ew.steps[-1][1] == "ok" and "version ?" in ui_ew.steps[-1][2],
          (res_ew, ui_ew.steps))

    # 10e. Hub started by step + connected >= 0.32.0 -> ok, hub stop IS called
    res_hs, ui_hs, _, cli_hs, _, _, _ = _run_case(
        [None, {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]}],
        [{"ok": True}, {"ok": True}],
    )
    check("chrome_extension: hub started + connected >= want -> ok, hub stop called",
          res_hs == ("ok", "0.32.0") and cli_hs == [("ensure",), ("hub", "stop")],
          (res_hs, cli_hs))

    # 10f. Connected but older -> the hub moves to the new code, the extension updates itself -> ok, no Reload asked
    res_old, ui_old, _, _, ln_old, cp_old, _ = _run_case([
        {"pid": 4242, "port": 8765},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.31.0"}]},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.31.0"}]},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
    ])
    check("chrome_extension: older connected -> «updates itself» note + wait -> ok, no Reload, no confirm/launch/copy",
          res_old == ("ok", "0.32.0")
          and not ui_old.confirm_calls and not ln_old and not cp_old
          and [txt for _, txt in ui_old.notes] == [_t_en["ext_self"].format(new="0.32.0")]
          and ui_old.steps[0][1] == "skip" and ui_old.steps[-1] == (_t_en["ext_wait_self"], "ok", _t_en["ext_ok"].format(name="Chrome", v="0.32.0"))
          and ui_old.restart_calls == [_inst.version_of(_inst.DEST)],
          (res_old, ui_old.notes, ui_old.steps, ui_old.restart_calls))

    # 10f2. Older and it doesn't update itself (an extension before 0.34, or its panel stays open) -> Reload note -> ok
    def _reloads_after_note(path: str, ui) -> dict:
        if path == "/api/status":
            return {"pid": 4242, "port": 8765}
        pressed = any("Reload" in txt for _, txt in ui.notes)  # the user presses Reload once they're told to
        return {"browsers": [{"where": "local", "connected": True, "name": "Chrome",
                              "version": "0.32.0" if pressed else "0.31.0"}]}

    res_rl, ui_rl, _, _, _, _, _ = _run_case([], hub_fn=_reloads_after_note)
    check("chrome_extension: older that doesn't update itself -> quiet skip, then the Reload note and wait -> ok",
          res_rl == ("ok", "0.32.0")
          and [txt for _, txt in ui_rl.notes] == [_t_en["ext_self"].format(new="0.32.0"),
                                                 _t_en["ext_reload"].format(page="chrome://extensions", new="0.32.0")]
          and (_t_en["ext_wait_self"], "skip", _t_en["ext_timeout"].format(n=1)) in ui_rl.steps
          and ui_rl.steps[-1][0] == _t_en["ext_wait_reload"] and ui_rl.steps[-1][1] == "ok",
          (res_rl, ui_rl.notes, ui_rl.steps))

    # 10f3. Enter while it waits for the self-update -> skipped, no Reload fallback
    res_se, ui_se, _, _, _, _, _ = _run_case(
        [{"pid": 4242, "port": 8765}]
        + [{"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.31.0"}]}] * 10,
        keys=[["enter"]],
    )
    check("chrome_extension: Enter during the self-update wait -> todo, no Reload note",
          res_se == ("todo", "") and [txt for _, txt in ui_se.notes] == [_t_en["ext_self"].format(new="0.32.0")]
          and ui_se.steps[-1] == (_t_en["ext_wait_self"], "skip", _t_en["ext_skipped"]),
          (res_se, ui_se.notes, ui_se.steps))

    # 10f4. A hub on older code is restarted first (said in the step); one the step started itself is not
    res_rs, ui_rs, _, _, _, _, _ = _run_case([
        {"pid": 4242, "port": 8765},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
    ], restart_result="restarted")
    res_st, ui_st, _, _, _, _, _ = _run_case(
        [None, {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]}],
        [{"ok": True}, {"ok": True}],
    )
    check("chrome_extension: a running hub is moved to the new code first; a hub it starts isn't",
          res_rs == ("ok", "0.32.0") and len(ui_rs.restart_calls) == 1 and not ui_st.restart_calls
          and res_st == ("ok", "0.32.0"),
          (res_rs, ui_rs.restart_calls, ui_st.restart_calls))

    # 10g. Previously paired, away -> waits EXT_WAIT_KNOWN, reconnects with >= want -> ok, no confirm
    res_aw, ui_aw, _, _, ln_aw, cp_aw, _ = _run_case([
        {"pid": 4242, "port": 8765},
        {"browsers": [{"where": "local", "connected": False, "name": "Chrome", "version": "0.32.0"}]},
        {"browsers": [{"where": "local", "connected": False, "name": "Chrome", "version": "0.32.0"}]},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
    ])
    check("chrome_extension: known but away -> wait_known reconnects -> ok, no confirm",
          res_aw == ("ok", "0.32.0") and not ui_aw.confirm_calls and not ln_aw and not cp_aw
          and ui_aw.steps[0][1] == "skip" and ui_aw.steps[-1][1] == "ok",
          (res_aw, ui_aw.steps))

    # 10g2. Previously paired, away -> reconnects with OLDER version -> step skips (not ok!), then Reload -> ok
    res_ao, ui_ao, _, _, ln_ao, cp_ao, _ = _run_case([
        {"pid": 4242, "port": 8765},
        {"browsers": [{"where": "local", "connected": False, "name": "Chrome", "version": "0.31.0"}]},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.31.0"}]},
        {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
    ])
    check("chrome_extension: known away reconnects older -> skip (not ok) + it updates itself -> ok",
          res_ao == ("ok", "0.32.0")
          and not ui_ao.confirm_calls and not ln_ao and not cp_ao
          and ui_ao.steps[1][1] == "skip" and "0.31.0" in ui_ao.steps[1][2]
          and any("updates itself" in txt for _, txt in ui_ao.notes)
          and ui_ao.steps[-1][1] == "ok",
          (res_ao, ui_ao.steps, ui_ao.notes))

    # 10h. Never paired, confirm=False -> todo, no launch/copy, hub stop called when started
    res_no, ui_no, _, cli_no, ln_no, cp_no, _ = _run_case(
        [None, {"browsers": []}],
        [{"ok": True}, {"ok": True}],
        confirms=[False],
    )
    check("chrome_extension: never paired + confirm=False -> todo, no launch/copy, hub stop called",
          res_no == ("todo", "") and len(ui_no.confirm_calls) == 1
          and not ln_no and not cp_no and cli_no == [("ensure",), ("hub", "stop")],
          (res_no, ui_no.confirm_calls, ln_no, cp_no, cli_no))

    # 10i. Never paired, confirm=True -> launch + copy_text, connects on 2nd poll -> ok
    res_yes, ui_yes, _, cli_yes, ln_yes, cp_yes, _ = _run_case(
        [
            {"pid": 4242, "port": 8765},
            {"browsers": []},
            {"browsers": []},
            {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
        ],
        confirms=[True],
    )
    check("chrome_extension: never paired + confirm=True -> launch+copy, connects -> ok, no stop",
          res_yes == ("ok", "0.32.0")
          and len(ui_yes.confirm_calls) == 1
          and ln_yes == [["open", "-a", "Google Chrome", "chrome://extensions"]]
          and cp_yes == [_inst.BROWSER_EXT]
          and ("hub", "stop") not in cli_yes,
          (res_yes, ln_yes, cp_yes, cli_yes))

    # 10i2. macOS open -a with URL fails -> fallback to open -a <app> without URL + ext_opened_app note
    if sys.platform == "darwin":
        res_fb, ui_fb, _, _, ln_fb, _, _ = _run_case(
            [
                {"pid": 4242, "port": 8765},
                {"browsers": []},
                {"browsers": [{"where": "local", "connected": True, "name": "Chrome", "version": "0.32.0"}]},
            ],
            confirms=[True],
            launch_fn=lambda cmd: len(cmd) == 3,
        )
        check("chrome_extension: macOS open -a URL fails -> fallback without URL + manual page note",
              res_fb == ("ok", "0.32.0")
              and ln_fb == [["open", "-a", "Google Chrome", "chrome://extensions"], ["open", "-a", "Google Chrome"]]
              and any("manually" in txt for _, txt in ui_fb.notes),
              (res_fb, ln_fb, ui_fb.notes))

    # 10j. Wait interrupted by Enter/esc/q -> skip, todo
    res_sk, ui_sk, _, _, ln_sk, cp_sk, _ = _run_case(
        [{"pid": 4242, "port": 8765}, {"browsers": []}, {"browsers": []}, {"browsers": []}],
        confirms=[True],
        keys=[["enter"]],
    )
    check("chrome_extension: Enter during wait -> skip, todo",
          res_sk == ("todo", "") and len(ln_sk) == 1 and len(cp_sk) == 1
          and ui_sk.steps[-1][1] == "skip",
          (res_sk, ui_sk.steps))

    # 10k. Wait timeout -> warn, todo
    res_to, ui_to, _, _, _, _, _ = _run_case(
        [{"pid": 4242, "port": 8765}] + [{"browsers": []}] * 30,
        confirms=[True],
    )
    check("chrome_extension: wait timeout -> warn, todo",
          res_to == ("todo", "") and ui_to.steps[-1][1] == "warn",
          (res_to, ui_to.steps))

    # 10l. fail_over during confirm -> returns todo without launch/copy/KeyReader; wait_extension skips KeyReader
    res_fo, ui_fo, _, _, ln_fo, cp_fo, kr_fo = _run_case(
        [{"pid": 4242, "port": 8765}, {"browsers": []}],
        confirms=[True],
        fail_on_confirm=True,
    )
    we_plain = _inst.wait_extension(_FakeUI(rich=False, interactive=False), _t_en, "w", "0.32.0", 0.05)
    check("chrome_extension: fail_over on confirm -> todo without launch/copy/KeyReader",
          res_fo == ("todo", "") and not ln_fo and not cp_fo and kr_fo == 0 and we_plain is None,
          (res_fo, ln_fo, cp_fo, kr_fo, we_plain))
finally:
    _inst.hub_get = _saved_ext["hub_get"]
    _inst.browser_cli = _saved_ext["browser_cli"]
    _inst.launch = _saved_ext["launch"]
    _inst.copy_text = _saved_ext["copy_text"]
    _inst.extension_version_of = _saved_ext["extension_version_of"]
    _inst.extensions_page = _saved_ext["extensions_page"]
    _inst.tui.KeyReader = _saved_ext["KeyReader"]
    _inst.EXT_WAIT = _saved_ext["EXT_WAIT"]
    _inst.EXT_WAIT_KNOWN = _saved_ext["EXT_WAIT_KNOWN"]
    _inst.EXT_WAIT_SELF = _saved_ext["EXT_WAIT_SELF"]
    _inst.restart_stale_hub = _saved_ext["restart_stale_hub"]
    if _saved_ext["no_ensure"] is None:
        os.environ.pop("AGP_BROWSER_NO_ENSURE", None)
    else:
        os.environ["AGP_BROWSER_NO_ENSURE"] = _saved_ext["no_ensure"]

# ── 11. Unit tests for install.cli_mcp_permissions ──
_saved_cli_app = _inst.cli_app
_t_ru = _inst.UI_TEXT["ru"]
_cli_cfg = os.path.expanduser(os.path.join("~", ".gemini", "antigravity-cli", "settings.json"))
try:
    def _reset_cli_cfg(initial=None):
        if os.path.exists(_cli_cfg):
            os.remove(_cli_cfg)
        if initial is not None:
            os.makedirs(os.path.dirname(_cli_cfg), exist_ok=True)
            with open(_cli_cfg, "w", encoding="utf-8") as f:
                json.dump(initial, f)

    # 11a. agy not installed -> returns None, no confirm, no file written
    _reset_cli_cfg()
    _inst.cli_app = lambda: (False, "")
    ui_no_agy = _FakeUI(rich=True, interactive=True, confirms=[True, True])
    res_no_agy = _inst.cli_mcp_permissions(ui_no_agy, _t_en, {"core", "browser"})
    check("cli_mcp_permissions: no agy -> None, no confirm, no file",
          res_no_agy is None and not ui_no_agy.confirm_calls and not os.path.exists(_cli_cfg),
          (res_no_agy, ui_no_agy.confirm_calls))

    # 11b. non-interactive -> returns None, no confirm, no file written
    _reset_cli_cfg()
    _inst.cli_app = lambda: (True, "1.5.22")
    ui_nt_mcp = _FakeUI(rich=False, interactive=False, confirms=[True, True])
    res_nt_mcp = _inst.cli_mcp_permissions(ui_nt_mcp, _t_en, {"core", "browser"})
    check("cli_mcp_permissions: non-interactive -> None, no confirm, no file",
          res_nt_mcp is None and not ui_nt_mcp.confirm_calls and not os.path.exists(_cli_cfg),
          (res_nt_mcp, ui_nt_mcp.confirm_calls))

    # 11c. interactive + defaults (True, False) -> writes core tools only, preserves foreign keys, no mcp(*)
    _reset_cli_cfg({"trustedWorkspaces": ["/tmp/p"]})
    ui_def = _FakeUI(rich=True, interactive=True, confirms=[True, False])
    res_def = _inst.cli_mcp_permissions(ui_def, _t_ru, {"core", "browser"})
    data_def = json.load(open(_cli_cfg, encoding="utf-8"))
    allow_def = data_def.get("permissions", {}).get("allow", [])
    check("cli_mcp_permissions: True/False -> core tools only, defaults (True, False), preserves foreign keys",
          res_def is not None and int(res_def["tools_allowed"]) == int(res_def["tools_total"]) > 0  # type: ignore[arg-type]
          and res_def["browser"] is False
          and [d for _, d in ui_def.confirm_calls] == [True, False]
          and data_def.get("trustedWorkspaces") == ["/tmp/p"]
          and all("browser_" not in r for r in allow_def)
          and "mcp(*)" not in allow_def,
          (res_def, ui_def.confirm_calls, allow_def))

    # 11d. interactive + True/True -> writes core + browser tools
    ui_both = _FakeUI(rich=True, interactive=True, confirms=[True, True])
    res_both = _inst.cli_mcp_permissions(ui_both, _t_ru, {"core", "browser"})
    allow_both = json.load(open(_cli_cfg, encoding="utf-8")).get("permissions", {}).get("allow", [])
    check("cli_mcp_permissions: True/True -> core + browser tools allowed",
          res_both is not None and res_both["browser"] is True
          and any("browser_" in r for r in allow_both) and "mcp(*)" not in allow_both,
          (res_both, allow_both))

    # 11e. interactive + False -> skips browser question, revokes rules
    ui_no = _FakeUI(rich=True, interactive=True, confirms=[False])
    res_no = _inst.cli_mcp_permissions(ui_no, _t_ru, {"core", "browser"})
    allow_no = json.load(open(_cli_cfg, encoding="utf-8")).get("permissions", {}).get("allow", [])
    check("cli_mcp_permissions: False -> skips browser question and revokes rules",
          res_no is not None and res_no["tools_allowed"] == 0 and res_no["browser"] is False
          and len(ui_no.confirm_calls) == 1 and allow_no == []
          and ui_no.steps[-1][1] == "skip",
          (res_no, ui_no.confirm_calls, allow_no))
finally:
    _inst.cli_app = _saved_cli_app
    if os.path.exists(_cli_cfg):
        os.remove(_cli_cfg)

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
