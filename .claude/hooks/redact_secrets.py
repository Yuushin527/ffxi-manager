"""Claude Code のフック: 道具の結果に混ざった API キー・パスワードの値を、AI に渡る前に伏せ字にする（2026-12-22 Ken 指示）。

きっかけ: 2026-12-22 ys-ken が設定ファイルを丸ごと表示し、API キーを会話の画面に出した。同じ事故が何度もあった。
開く前に止める見張り（block_secret_vault.py・block_local_config_dump.py）をすり抜けた値を、ここで消す。

- PostToolUse（すべての道具）: 結果の文字から、鍵の形・KEY=値 の形・local-config.md にある値を探して伏せ字にする。
  結果の形は道具ごとに違い、形が崩れると置き換えが効かないので、形はそのままで中の文字だけを直す。
- PreToolUse（書く道具とコマンド）: 伏せ字をファイルやコマンドに書き戻す操作を止める（本物の値を伏せ字で上書きして壊さないため）。

防げないもの: 失敗したコマンドの出力（Claude Code が置き換えを受け付けない）、決まった形も名前も無い値、画像の中の値、ユーザーが貼った値。
このフックが自分で壊れたとき（例外）は通す側に倒す。

正本は ys-nami/.claude/hooks/redact_secrets.py。ほかのリポジトリへは同じ中身を写す（tools/secret_guard_install.py --project）。
本物を直接書き換えない。一時フォルダの写しで直し、ys-nami の tools/redact_test.py <写し> が通ってから入れ替える。説明は ys-nami の docs/secret-guard.md
"""
import json
import os
import re
import sys

MASK = "［伏せ字" + ":値は非表示］"  # この 1 行の編集が止まらないように、つないで作る
NAME = r"(?:pass(?!port|eng|ed|ive)(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)"

# 値そのものの形で分かるもの
SHAPES = [re.compile(p) for p in (
    r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|$)",
    r"\bGCDC_[A-Za-z0-9_\-.+/=]{16,}",
    r"\bsk-[A-Za-z0-9_-]{20,}",
    r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
    r"\bwhsec_[A-Za-z0-9+/=]{16,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    r"\bgithub_pat_[A-Za-z0-9_]{30,}",
    r"\bAIza[A-Za-z0-9_-]{30,}",
    r"\bAKIA[A-Z0-9]{16}\b",
    r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
)]
URL_LOGIN = re.compile(r"(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,20}://[^\s/:@'\"]{1,200}:)([^\s/@'\"]{1,200})(@)", re.I)
BEARER = re.compile(r"(\b(?:Bearer|Basic)\s+)([A-Za-z0-9_\-.+/=]{16,})")
# KEY=値・KEY: 値・"key": "値"。コードを巻き込まないよう、値の形は looks_secret で見る
ASSIGN = re.compile(
    r"((?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,60}?" + NAME + r"[A-Za-z0-9_-]{0,40}[\"'`*\]]{0,4}[ \t]*(?:=>|[:=：＝])[ \t]*)([\"'`]?)([!#-&(-+\--:<-_a-~]{6,})", re.I)  # 値は ASCII だけ。re.I と \u0080-\uffff の除外を混ぜると k・s まで除かれる
JA = re.compile(r"((?:パスワード|暗証番号|API ?キー|秘密鍵|トークン)[*`]*[ \t]*[:=：＝][ \t]*[`\"']?)([!-~]{6,})")

CODE = re.compile(r"[()<>{}［\\]")
WRITE_KEYS = {"Write": ("content",), "Edit": ("old_string", "new_string"), "MultiEdit": ("edits",),
              "NotebookEdit": ("new_source",), "Bash": ("command",), "PowerShell": ("command",)}


def looks_secret(v):
    if v[0] in "$%<{([［" or CODE.search(v):  # 変数・コード・見本・もう伏せたもの
        return False
    if re.match(r"(?:https?:|\.{0,2}/|[A-Za-z]:/)", v) or re.fullmatch(r"[\w.-]+/\S*\.\w{1,5}(?::\d+)?:?", v):  # URL・場所
        return False
    if re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", v):  # KEY の名前
        return False
    if re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)+", v) and not re.search(r"\d", v):  # os.environ など
        return False
    return bool(re.search(r"\d", v) and re.search(r"[A-Za-z]", v)) or bool(re.search(r"[!@#%^&*+~?]", v))


def local_values(roots):
    """その PC の設定ファイルにある秘密の値（形で分からないものも、値そのものと比べて消す）"""
    line = re.compile(r"[\s*-]*[A-Za-z0-9_-]*" + NAME + r"[A-Za-z0-9_-]*\s*[:=]\s*(.+?)\s*", re.I)
    out = set()
    for root in roots:
        try:
            with open(os.path.join(root, "local-config.md"), encoding="utf-8", errors="replace") as f:
                for s in f:
                    m = line.fullmatch(s)
                    if m and len(m.group(1)) >= 6:
                        out.add(m.group(1))
        except (OSError, TypeError):
            pass
    return sorted(out, key=len, reverse=True)


def redact(s, values=()):
    for v in values:
        s = s.replace(v, MASK)
    for r in SHAPES:
        s = r.sub(MASK, s)
    s = URL_LOGIN.sub(lambda m: m.group(1) + MASK + m.group(3) if m.group(2) != MASK else m.group(0), s)
    s = BEARER.sub(lambda m: m.group(1) + MASK, s)

    def assign(m):
        # 注文ページなどの URL の ?token=… は、ユーザーがリンクとして渡し、作業の手がかりに使うので残す
        if m.group(1).lower() == "token=" and m.string[max(0, m.start() - 1):m.start()] in ("?", "&", ";"):
            return m.group(0)
        return m.group(1) + m.group(2) + MASK if looks_secret(m.group(3)) else m.group(0)

    s = ASSIGN.sub(assign, s)
    return JA.sub(lambda m: m.group(1) + MASK if looks_secret(m.group(2)) else m.group(0), s)


def walk(x, values, key=None):
    if isinstance(x, str):
        return x if key == "base64" else redact(x, values)
    if isinstance(x, list):
        return [walk(v, values) for v in x]
    if isinstance(x, dict):
        return {k: walk(v, values, k) for k, v in x.items()}
    return x


def say(text):
    try:
        sys.stderr.buffer.write((text + "\n").encode("utf-8"))
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        if data.get("hook_event_name") == "PreToolUse":
            ti = data.get("tool_input") or {}
            keys = WRITE_KEYS.get(data.get("tool_name") or "", ())
            if any(MASK in json.dumps(ti.get(k), ensure_ascii=False) for k in keys):
                say("止めました: 伏せ字になっている値を、ファイルやコマンドに書き戻そうとしています。本物の値を壊すおそれがあります。"
                    "その行には触らず、ほかの行だけを Edit で直してください。値が要るときは、値を表示せずコードの中で読んでください。")
                return 2
            return 0
        before = data.get("tool_response")
        after = walk(before, local_values({os.environ.get("CLAUDE_PROJECT_DIR"), data.get("cwd")} - {None, ""}))
        if after != before:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {  # ASCII だけで書く（文字コードに左右されない）
                "hookEventName": "PostToolUse",
                "updatedToolOutput": after,
                "additionalContext": "結果に API キーかパスワードらしい値があったので伏せ字にしました（2026-12-22 Ken 指示）。値を画面に出す別の方法は探さないでください。"
                                     "このファイルを直すときは、伏せ字の行に触らず、ほかの行だけを Edit で直してください（丸ごと書き直すと本物の値が壊れます）。",
            }}))
    except Exception as e:  # noqa: BLE001  中身は出さない
        say(f"redact_secrets.py: 伏せ字の処理ができませんでした（{type(e).__name__}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
