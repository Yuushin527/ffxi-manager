"""Claude Code の PreToolUse フック: パスワードの保存庫を、中身が画面に出る道具で開く操作を止める（2026-12-13 Ken 指示）。

きっかけ: 2026-12-13 ys-ken が保存庫を grep で開き、値を隠す処理が効かずにパスワードが画面に出た。
「値は画面に出さない」はどの CC の CLAUDE.md にもあるが、注意だけでは防げなかったので仕組みで止める。

止めるもの:
- Read・Grep で、場所の欄（file_path・path・glob）が保存庫のファイルのもの
- Bash・PowerShell で、コマンドに保存庫のファイル名が入っているもの
  （.env だけは、cat・grep・Get-Content などの「中身を出す」言葉と一緒のときだけ。cp .env.example .env などは通す）
保存庫のファイル名: pass*.md/txt/json/env/csv（passwords.md・Passwords_for_Freedom.txt など）、secret*.env/json/txt、.env
値はコードの中（ys-nami の tools/shared_config.py、ys-freedom の brave_claude.py fill-secret など）で読み、画面には KEY 名しか出さない。

このフックが自分で壊れたとき（例外）は通す側に倒す（V ドライブの見張りと違い、壊れて全部の道具が止まるのを避ける）。
止めるときは exit 2（stderr の文が Claude に届く）。

正本は ys-nami/.claude/hooks/block_secret_vault.py。ほかのリポジトリへは同じ中身を写す。
本物を直接書き換えない（書きかけの間も動いている）。一時フォルダの写しで直して、確かめ（ys-nami の tools/secret_guard_test.py）が通ってから入れ替える。
"""
import json
import re
import sys

VAULT = re.compile(r"(?<![a-z0-9_])(pass[\w*?]*\.(md|txt|json|env|csv)|secrets?[\w*?]*\.(env|json|txt))(?![a-z0-9_])", re.I)
DOTENV = re.compile(r"""(^|[\s/\\'"`=(<])\.env(\.local|\.production)?(?=$|[\s'"`;|&)>])""", re.I)
READER = re.compile(
    r"(?<![a-z0-9_-])(cat|type|head|tail|less|more|grep|egrep|rg|sed|awk|strings|xxd|od|nl|bat|source|"
    r"get-content|gc|select-string|sls|findstr|import-csv|python\w*|node|perl|ruby|php|powershell|pwsh)(?![a-z0-9_-])",
    re.I,
)
PATH_KEYS = ("file_path", "path", "glob", "notebook_path")
MSG = (
    "パスワードの保存庫を、中身が画面に出る道具（Read・Grep・Bash・PowerShell）で開く操作は止める決まりです"
    "（2026-12-13 Ken 指示。値を画面に出した事故の再発防止）。値はコードの中で読み、画面には KEY 名だけを出してください"
    "（ys-nami の tools/shared_config.py など）。値を出さずに済む別の道が無ければ、ここでやめて Ken に伝えてください。"
    "コミットの文などで名前を書いただけなら、ファイル名を書かずに言い換えてください。"
)


def hit(tool, ti):
    if tool in ("Read", "Grep"):
        for k in PATH_KEYS:
            v = ti.get(k)
            if isinstance(v, str) and (VAULT.search(v) or DOTENV.search(v)):
                return True
        return False
    if tool in ("Bash", "PowerShell"):
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            return False
        if VAULT.search(cmd):
            return True
        return bool(DOTENV.search(cmd) and READER.search(cmd))
    return False


def say(text):
    """stderr の文字コードに関係なく UTF-8 で書く。書けなくても落ちない（止める判定が文の書き出しで崩れないように）"""
    try:
        sys.stderr.buffer.write((text + "\n").encode("utf-8"))
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        blocked = hit(data.get("tool_name") or "", data.get("tool_input") or {})
    except Exception as e:  # noqa: BLE001  壊れたときは通す（全部の道具が止まらないように）
        say(f"block_secret_vault.py: 判定できなかったので通しました（{type(e).__name__}）")
        return 0
    if blocked:
        say(MSG)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
