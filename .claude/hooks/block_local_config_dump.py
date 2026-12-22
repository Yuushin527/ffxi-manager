# -*- coding: utf-8 -*-
"""local-config.md の中身(トークン・キー)を丸ごと表示する操作を止める見張り。

背景: 開始チェックで AI が local-config.md を cat し、トークンが出力に出る事故が
11/18・11/19・11/28・11/29 の 4 回起きた。2026-12-09 院長の了承で追加。

止めるもの:
- Read ツールで local-config.md を開く
- Grep ツールで local-config.md の中身を表示する(PC_NAME を探す場合だけ通す)
- Bash / PowerShell で local-config.md を表示・読み出しするコマンド
  (cat / type / Get-Content / head / tail / less / more / sed / awk / python など)
通すもの:
- grep / Select-String で行を絞って読む(例: grep -E '^PC_NAME' local-config.md)
- scripts/*.sh の中での読み出し(コマンド行に local-config.md が出てこないため)

正本は 2026-12-22 から ys-nami/.claude/hooks/block_local_config_dump.py(もとは ys-muscle)。ほかのリポジトリへは同じ中身を写す(ys-nami の tools/secret_guard_install.py --project)。

止めるときは exit 2 と理由(stderr)。読み込みに失敗したら何もしない(exit 0)。
"""
import json
import re
import sys

NAME = "local-config.md"
DUMP_WORDS = (
    "cat", "type", "gc", "get-content", "head", "tail", "less", "more", "bat",
    "nl", "od", "xxd", "hexdump", "strings", "sed", "awk", "perl", "ruby",
    "python", "python3", "py", "node", "notepad", "code", "vim", "vi", "nano",
    "cp", "copy", "copy-item", "tee", "out-file", "set-content", "base64",
)
DUMP_RE = re.compile(
    r"(?<![\w.-])(" + "|".join(re.escape(w) for w in DUMP_WORDS) + r")(?:\.exe)?(?![\w-])",
    re.IGNORECASE,
)

MSG = (
    "local-config.md にはトークンが入っているため、中身を丸ごと表示する操作は止めています。"
    "PC 名は grep -E '^PC_NAME' local-config.md の1行だけで読んでください。ほかの設定も、要る行だけを grep で読みます。"
    "行を足すときは echo 'KEY: 値' >> local-config.md が使えます"
    "(.claude/hooks/block_local_config_dump.py)"
)


def block():
    sys.stderr.buffer.write((MSG + "\n").encode("utf-8"))
    sys.stderr.flush()
    sys.exit(2)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}

    if tool == "Read":
        if str(ti.get("file_path", "")).replace("\\", "/").lower().endswith("/" + NAME):
            block()
        return

    if tool == "Grep":
        path = str(ti.get("path", "")).replace("\\", "/").lower()
        if path.endswith(NAME) and ti.get("output_mode") == "content":
            if "PC_NAME" not in str(ti.get("pattern", "")):
                block()
        return

    if tool in ("Bash", "PowerShell"):
        cmd = str(ti.get("command", ""))
        if NAME not in cmd.lower():
            return
        # local-config.md が出てくるコマンドの区切り(; && || | 改行)ごとに調べる
        for seg in re.split(r"&&|\|\||[;\n|]", cmd):
            if NAME in seg.lower() and DUMP_RE.search(seg):
                block()
        return


if __name__ == "__main__":
    main()
