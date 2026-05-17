# scripts/prepare_source.py
import re
from pathlib import Path
from bs4 import BeautifulSoup

DATA_DIR = Path(__file__).parent.parent / "data"


def process_html(text: str, source_id: str = "") -> str:
    """Обробка HTML файлів через BeautifulSoup."""
    soup = BeautifulSoup(text, 'html.parser')

    # Видаляємо стандартні непотрібні блоки
    for tag in soup.find_all(['script', 'style', 'nav', 'header',
                               'footer', 'aside', 'noscript']):
        tag.decompose()

    # Видаляємо специфічні блоки з metadata
    # post-info після статті містить "4331 Words", дату, git hash
    for tag in soup.find_all(class_=['post-info', 'post-nav',
                                      'navheader', 'navfooter',
                                      'docComments']):
        tag.decompose()

    # Шукаємо основний контент — порядок важливий
    main = (
        soup.find('article') or      # temp1.html — стаття про індекси
        soup.find(id='docContent') or # temp4.html — PostgreSQL docs
        soup.find('main') or
        soup.find(class_='content') or
        soup.find('body') or
        soup
    )

    text = main.get_text(separator='\n')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    lines = [line.strip() for line in lines]
    lines = [line for line in lines if line]
    return '\n'.join(lines).strip()


def process_md(text: str) -> str:
    """
    Обробка Markdown файлів — мінімальна очистка.
    Markdown вже читабельний текст, не треба парсити теги.
    """
    # Прибираємо Windows line endings
    text = text.replace('\r\n', '\n').replace('\r', '\n')

    # Прибираємо rst підкреслення заголовків (рядки з самих = або -)
    # Наприклад:  "Заголовок\n=========" → "Заголовок"
    text = re.sub(r'\n[=\-]{3,}\n', '\n', text)

    lines = text.split('\n')
    lines = [line.strip() for line in lines]
    lines = [line for line in lines if line]
    return '\n'.join(lines).strip()


def process_file(path: Path) -> str:
    """
    Визначаємо формат по розширенню і викликаємо відповідну функцію.
    Кожен формат має свою логіку очистки — не змішуємо їх.
    """
    text = path.read_text(encoding="utf-8", errors="ignore")

    if path.suffix == '.html':
        return process_html(text)
    elif path.suffix in ('.md', '.rst', '.txt'):
        return process_md(text)
    else:
        # Невідомий формат — повертаємо як є з мінімальною очисткою
        print(f"  ⚠️  Невідомий формат: {path.suffix}, обробляємо як текст")
        return process_md(text)


def main():
    parts = []

    files = [
        ("# PostgreSQL Indexes — Introduction", DATA_DIR / "temp1.html"),
        ("# PostgreSQL Query Planner Notes",    DATA_DIR / "temp2.md"),
        ("# PostgreSQL Command Cheatsheet",     DATA_DIR / "temp3.md"),
        ("# PostgreSQL Advanced Features",      DATA_DIR / "temp4.html"),
    ]

    for title, path in files:
        print(f"Processing {path.name} ({path.suffix})...")
        if path.suffix == '.html':
            content = process_html(path.read_text(encoding="utf-8", errors="ignore"))
        else:
            content = process_md(path.read_text(encoding="utf-8", errors="ignore"))
        parts.append(f"{title}\n\n{content}")

    result = "\n\n---\n\n".join(parts)
    output = DATA_DIR / "source.md"
    output.write_text(result, encoding="utf-8")

    print(f"\nDone! source.md: {len(result)} chars / ~{len(result.split())} words")


if __name__ == "__main__":
    main()