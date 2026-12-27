"""Excel operations executed with the project Python from the GTK frontend."""

import json
from pathlib import Path
import sys
import tempfile

from workbook_document import WorkbookDocument


def create_links(source, destination):
    from excel import detect_table
    from make_links_template import main
    from contextlib import redirect_stdout

    table = detect_table(Path(source).resolve())
    if not table:
        raise ValueError("Не удалось распознать таблицу.")
    destination = Path(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        generated = Path(folder) / "links.xlsx"
        with redirect_stdout(sys.stderr):
            main([table], generated)
        destination.hardlink_to(generated)


def links(path, sheet, changes=None):
    doc = WorkbookDocument(path, mode="links")
    try:
        if sheet not in doc.workbook.sheetnames:
            raise ValueError(f"В файле ссылок нет листа «{sheet}».")
        ws = doc.workbook[sheet]
        if changes:
            if changes["fingerprint"] != doc.digest.hex():
                raise ValueError("Файл ссылок изменился. Откройте его заново.")
            for row, col, value in changes["edits"]:
                doc.set_value(sheet, row, col, value)
            doc.save()
        rows = []
        for row in range(2, ws.max_row + 1):
            article = ws.cell(row, 1).value
            if not article:
                continue
            for col in range(3, ws.max_column + 1):
                if doc.can_edit(sheet, row, col):
                    rows.append(
                        [
                            row,
                            col,
                            str(article),
                            str(ws.cell(1, col).value),
                            str(ws.cell(row, col).value or ""),
                        ]
                    )
        if not rows:
            raise ValueError("В книге нет доступных для правки ссылок.")
        return dict(fingerprint=doc.digest.hex(), rows=rows)
    finally:
        doc.close()


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        result = {"create": create_links, "links": links}[request["action"]](
            **request["args"]
        )
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        sys.exit(str(exc))
