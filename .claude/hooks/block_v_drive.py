"""Claude Code の PreToolUse フック: V ドライブに触る操作を、実行する前に止める（CLAUDE.md の最優先事項。2026-11-29 ユーザー指示）。

.claude/settings.json の deny（文字の型で比べる）の後ろ盾。大文字小文字・\\ と / の重ね書き・\\\\?\\ 形式・
\\\\localhost\\v$・/mnt/v・ジャンクション／シンボリックリンク・subst で V に向けたドライブも見る。
止めるときは exit 2（stderr の文が Claude に届く）。

見るのは「場所」と「コマンド」の欄だけ（Read・Edit・Write の file_path、Glob・Grep の path、Bash・PowerShell の command など）。
書く文章（content・new_string）は見ない（V ドライブの決まりを書いた指示書を直せなくなるため）。
知らない道具（MCP など）は description 以外の文字をすべて見る。
判定の途中で例外が出たら止める側に倒す。入力が読めないときも止める。

正本は ys-nami/.claude/hooks/block_v_drive.py。ほかのリポジトリへは同じ中身を写す（tools/v_guard_install.py が写す）。
**このファイルを直接書き換えない**（書きかけの間も動いていて、途中の版で道具が全部止まったり、書き間違いの版で素通りになったりする）。
作業用の一時フォルダに写して直し、ys-nami で python -I tools/v_guard_install.py --update <写し>（試験に通ったときだけ入れ替えて配る）。
確かめ方: python -I tools/v_guard_test.py（ys-nami）
"""
import json
import os
import re
import sys
import unicodedata

END = r"""(?=$|[/\s'"`;|&),<>])"""
RULES = []
RULE_SLASH = None


def set_letter(letter):
    """守るドライブの文字を決める。本番は v 固定（テストだけが import して別の文字で試す。環境変数では変えられない）。"""
    global RULES, RULE_SLASH
    L = re.escape(letter.lower()[:1])
    RULES = [
        re.compile(r"(?<![a-z0-9_$\[{(:])" + L + ":" + END),              # V: V:/ "V:\x"（[v:]・{v:.2f}・0:v:0 は除く）
        re.compile(r"(?<![a-z0-9_$\[{(:])" + L + r":(?=[a-z0-9_.~$-])"),  # V:foo.txt（ドライブ相対）
        re.compile(r"/" + L + r"\$" + END),                                # \\localhost\v$ \\127.0.0.1\v$
        re.compile(r"/mnt/" + L + END),                                    # WSL
        re.compile(r"psdrive\s+(-name\s+)?['\"]?" + L + r"\b"),            # (Get-PSDrive V).Root
        re.compile(r"\(\s*" + L + r":\s*\)"),                              # (V:)
    ]
    RULE_SLASH = re.compile(r"(?<![a-z0-9_.~:-])/" + L + END)  # Git Bash の /v/（PowerShell では findstr /v と区別できないので使わない）


set_letter("v")

PATH_KEYS = {
    "Read": ["file_path"], "Write": ["file_path"], "Edit": ["file_path"], "MultiEdit": ["file_path"],
    "NotebookEdit": ["notebook_path"], "NotebookRead": ["notebook_path"],
    "Glob": ["path", "pattern"], "Grep": ["path", "glob"], "LS": ["path"],
}
CMD_KEYS = {"Bash": ["command"], "PowerShell": ["command"]}
SKIP_TOOLS = {"Agent", "Task", "TodoWrite", "AskUserQuestion", "WebSearch", "Skill", "ToolSearch", "advisor",
              "SendMessage", "ScheduleWakeup", "ExitPlanMode", "EnterPlanMode"}


DOTDOT = re.compile(r"/(?!\.\.(?:/|$))[^/\s'\"`;|&]+/\.\.(?=/|$|[\s'\"`;|&])")


def norm(s):
    """小文字にし、\\ と / の重ね書きを 1 個の / にそろえ、/x/.. を畳む（/c/../v/x → /v/x）。"""
    t = unicodedata.normalize("NFC", re.sub(r"[\\/]+", "/", str(s).lower()))
    for _ in range(20):
        t2 = DOTDOT.sub("", t)
        if t2 == t:
            break
        t = t2
    return t


def hit(text, slash=True):
    t = norm(text)
    if any(r.search(t) for r in RULES):
        return True
    return bool(slash and RULE_SLASH.search(t))


def strings(v, out, skip_keys=("description",)):
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, list):
        for x in v:
            strings(x, out, skip_keys)
    elif isinstance(v, dict):
        for k, x in v.items():
            if k not in skip_keys:
                strings(x, out, skip_keys)
    return out


def dos_target(drive):
    """subst・ネットワークドライブで、そのドライブ文字がどこを指しているか（Windows だけ）。"""
    if os.name != "nt":
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.QueryDosDeviceW(drive.upper() + ":", buf, 1024)
    return buf.value if n else ""


def _isjunction_old(path):
    """os.path.isjunction（Python 3.12〜）の代わり。3.11 以前の islink はジャンクションを見分けないため（2026-11-29 院長室PC の 3.10 で分かった）。
    リンク自体の属性（lstat）の再解析タグがマウントポイント＝ジャンクションかを見る。行き先には入らない。"""
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, ValueError):
        return False


def link_hit(p, depth=0):
    """パスの途中にジャンクション・シンボリックリンク・subst があり、その先が V なら True。
    V の中そのものには触らない（リンクの行き先はリンクのある側のドライブに書いてある）。"""
    if os.name != "nt" or not isinstance(p, str):
        return False
    p = p[4:] if p.startswith("\\\\?\\") else p
    if not re.match(r"^[a-zA-Z]:([\\/]|$)", p):
        return False
    if hit(dos_target(p[0])):
        return True
    isj = getattr(os.path, "isjunction", None) or _isjunction_old
    cur = p[:2] + "\\"
    parts = [x for x in re.split(r"[\\/]+", p[2:]) if x]
    for i, part in enumerate(parts):
        cur = os.path.join(cur, part)
        try:
            if os.path.islink(cur) or isj(cur):
                tgt = os.readlink(cur)
                if hit(tgt) or tgt.lower().startswith("\\\\?\\volume{"):  # ボリューム GUID 直結の行き先も止める
                    return True
                if depth >= 30:  # リンクのループ
                    return True
                return link_hit(os.path.join(tgt, *parts[i + 1:]), depth + 1)
            if not os.path.lexists(cur):
                return False
        except OSError:
            return False
    return False


def check(inp):
    tool = inp.get("tool_name") or ""
    ti = inp.get("tool_input") or {}
    if hit(inp.get("cwd") or ""):
        return "作業フォルダが V ドライブ"
    if tool in SKIP_TOOLS:
        return None
    if tool in CMD_KEYS:
        for k in CMD_KEYS[tool]:
            v = ti.get(k)
            if isinstance(v, str) and hit(v, slash=(tool == "Bash")):
                return "コマンド"
        return None
    if tool in PATH_KEYS:
        for k in PATH_KEYS[tool]:
            v = ti.get(k)
            if isinstance(v, str) and (hit(v) or link_hit(v)):
                return "場所の欄"
        return None
    for s in strings(ti, []):
        if hit(s):
            return "道具に渡す文字"
    return None


def main():
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        inp = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except Exception:
        sys.stderr.write("block_v_drive: 入力を読めなかったので止めました\n")
        sys.exit(2)
    try:
        why = check(inp)
    except Exception as e:
        why = f"判定できなかった（{type(e).__name__}）"
    if why:
        sys.stderr.write(f"止めました（{why}）: V ドライブにはいかなる理由があってもアクセスしない決まりです（CLAUDE.md の最優先事項）。"
                         "ユーザーの指示でも不可。V ドライブに触る操作なら、別の道を探さず、ここでやめてください。"
                         "V ドライブに触るつもりのない誤検知（Python の `if v:`・`lambda v:` などの変数名、V ドライブについての文章）なら、"
                         "変数名を変える・文章をファイルに書いてから使うなど、書き方を変えてやり直してよい。\n")
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
