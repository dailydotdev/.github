#!/usr/bin/env python3
"""Flag UK English spellings so copy stays in American English.

daily.dev writes all user-facing copy in American English. This check looks at
the lines a pull request adds (or, with --all, every tracked file) and reports
words spelled the UK way, with the American spelling to use instead.

Usage:
  check.py --base origin/main      # lines added since the merge base (CI)
  check.py --all                   # every tracked text file
  check.py --fix --base origin/main  # rewrite the flagged words in place

Ignoring a finding:
  * Put "american-english-ignore" anywhere on the line (in a comment) to skip
    it, e.g. a quote, a brand name such as Under Armour, or third-party text.
  * List path globs, one per line, in .american-english-ignore at the repository
    root to skip files such as legal text, migrations or vendored code.

Identifiers are left alone: a word joined to letters, digits or underscores
(organisation_id, colourPicker) is not a match, and neither are words inside
URLs or after "." or "/" (theme.colour, /favourites). In code files only string
literals are checked (plus markup text in JSX, Astro, Vue and Svelte files);
comments, docstrings and test files are skipped: the check is about copy people
read.
"""
import argparse, fnmatch, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORDS = json.load(open(os.path.join(HERE, 'uk-to-us.json'), encoding='utf-8'))
TOKEN = re.compile(r'(\\[ntr])?([A-Za-z]+)')
URL = re.compile(r'(?:https?://|www\.)\S+|\S+@\S+\.\w+')
INLINE_IGNORE = 'american-english-ignore'
# How each kind of file is read. Code files are lexed so that comments are
# skipped and, outside markup files, only string literals are checked: copy
# lives in strings, and code tokens such as `cancelled: Bool` are not copy.
STRINGS_ONLY = {'.ts', '.js', '.mjs', '.cjs', '.swift', '.kt', '.kts', '.java', '.go', '.rs', '.c', '.cc',
                '.cpp', '.h', '.cs', '.php', '.dart', '.scala', '.css', '.scss', '.less', '.py', '.sh', '.bash',
                '.zsh', '.ps1', '.proto', '.graphql', '.gql'}
# Markup files mix code with text people read (JSX, Astro, Vue): check all but comments.
MARKUP = {'.tsx', '.jsx', '.astro', '.vue', '.svelte'}
# Line-oriented config and scripts: skip comment lines, check the rest.
HASH_LINES = {'.yml', '.yaml', '.toml', '.rb', '.sql', '.ini', '.conf', '.cfg', '.tf', '.hcl', '.r',
              '.env', '.service', '.timer', '.socket', '.caddy', '.nginx', '.properties'}
HASH_NAMES = re.compile(r'(^|/)(Caddyfile|Dockerfile|Makefile|Procfile|Gemfile|Brewfile|CODEOWNERS|\.env|\.gitignore|'
                        r'\.dockerignore|\.npmignore|\.prettierignore|\.eslintignore|\.editorconfig)[^/]*$')
COMMENT = re.compile(r'^\s*(//|/\*|\*|#|--|\{/\*|<!--)')
# Test files describe behavior for developers; the copy they assert is checked where it is defined.
TEST_PATH = re.compile(r'(\.test\.|\.spec\.|_test\.|(^|/)test_[^/]*$|(^|/)(__tests__|tests?|e2e|__mocks__)/)')
# Files that are never copy.
DEFAULT_IGNORE = [
    '*.lock', '*-lock.json', '*-lock.yaml', 'go.sum', '*.min.js', '*.min.css', '*.map', '*.svg',
    'node_modules/*', '*/node_modules/*', 'vendor/*', '*/vendor/*', 'dist/*', '*/dist/*',
    'LICENSE*', '*/LICENSE*', 'CHANGELOG*', '*/CHANGELOG*',
    '.american-english-ignore', '*/uk-to-us.json',
    # generated code: protobuf, mocks, codegen output
    '*_pb2.py', '*_pb2_grpc.py', '*.pb.go', '*_generated.*', '*.generated.*', '*/generated/*',
    '*/mock/*', '*/mocks/*', '*_mock.go', 'mock_*.go', '*.d.ts',
]
# Lines in French, German, Spanish and other languages use words such as "centres"
# that are correct there; two or more of these letters mark a line as not English.
NON_ENGLISH = re.compile(r'[àâçéèêëîïôùûüÿœæäößñáíóú¿¡]', re.I)

def case_like(src, dst):
    if src.isupper(): return dst.upper()
    if src[:1].isupper(): return dst[:1].upper() + dst[1:]
    return dst

def load_ignore(root):
    globs = list(DEFAULT_IGNORE)
    path = os.path.join(root, '.american-english-ignore')
    if os.path.exists(path):
        for line in open(path, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#'): globs.append(line.rstrip('/') + ('*' if line.endswith('/') else ''))
    return globs

def ignored(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)

def git(*args):
    return subprocess.run(['git', *args], capture_output=True, check=True).stdout

def is_text(path):
    try:
        with open(path, 'rb') as f: return b'\0' not in f.read(8000)
    except OSError: return False

def added_lines(base):
    """Yield (path, line_no) for every line added since the merge base with `base`."""
    diff = git('diff', '--unified=0', '--no-color', '--no-ext-diff', '--diff-filter=AMR', f'{base}...HEAD').decode('utf-8', 'replace')
    path = None
    for line in diff.split('\n'):
        if line.startswith('+++ '):
            path = line[6:] if line.startswith('+++ b/') else None
        elif line.startswith('@@') and path:
            m = re.search(r'\+(\d+)(?:,(\d+))?', line)
            start, count = int(m.group(1)), int(m.group(2) or 1)
            for n in range(start, start + count): yield path, n


def lex(text, ext):
    """Return one class per character: 's' string, 'x' comment, 'c' anything else."""
    py = ext == '.py'
    shell = ext in ('.sh', '.bash', '.zsh', '.ps1')
    hash_comments = py or shell or ext == '.php'
    backtick = ext in ('.ts', '.js', '.mjs', '.cjs', '.tsx', '.jsx', '.astro', '.vue', '.svelte', '.go')
    interp = backtick and ext != '.go'
    triple = py or ext in ('.swift', '.kt', '.kts', '.scala', '.dart')
    markup = ext in MARKUP
    out, i, n = ['c'] * len(text), 0, len(text)

    def fill(a, b, k):
        for j in range(a, min(b, n)): out[j] = k

    while i < n:
        ch = text[i]
        if not (py or shell) and text.startswith('//', i) and not (i and text[i - 1] == ':'):
            e = text.find('\n', i); e = n if e < 0 else e; fill(i, e, 'x'); i = e
        elif not (py or shell) and text.startswith('/*', i):
            e = text.find('*/', i + 2); e = n if e < 0 else e + 2; fill(i, e, 'x'); i = e
        elif markup and text.startswith('<!--', i):
            e = text.find('-->', i + 4); e = n if e < 0 else e + 3; fill(i, e, 'x'); i = e
        elif hash_comments and ch == '#':
            e = text.find('\n', i); e = n if e < 0 else e; fill(i, e, 'x'); i = e
        elif triple and text.startswith(('"""', "'''"), i):
            q = text[i:i + 3]; e = text.find(q, i + 3); e = n if e < 0 else e + 3
            line_start = text.rfind('\n', 0, i) + 1
            # A Python triple-quoted string that opens a statement is a docstring.
            doc = py and re.fullmatch(r'\s*[rRuU]?', text[line_start:i]) is not None
            fill(i, e, 'x' if doc else 's'); i = e
        elif ch in '"\'' or (ch == '`' and backtick):
            if markup and ch == "'" and i and text[i - 1].isalpha():
                i += 1; continue  # an apostrophe in text, not a string
            j, code_at = i + 1, []
            while j < n and text[j] != ch:
                if text[j] == '\\': j += 1
                elif text[j] == '\n' and ch != '`': break
                elif ch == '`' and interp and text.startswith('${', j):
                    depth, k = 1, j + 2  # ${expression}: code, not copy
                    while k < n and depth:
                        depth += {'{': 1, '}': -1}.get(text[k], 0); k += 1
                    code_at.append((j, k)); j = k; continue
                j += 1
            fill(i, j + 1, 's')
            for a, b in code_at: fill(a, b, 'c')
            i = j + 1
        else:
            i += 1
    return out

CODE_PUNCT = re.compile(r'''[=;()\[\]]|=>|^\s*(import|export|const|let|var|if|else|return|case|type|interface|enum|function|class)\b|^\s*[.?:&|]|^\s*[\w.]+,\s*$|^\s*[\w.'"]+\??\s*:.*[,{(\[]\s*$''')

def markup_text(line):
    """Mark the characters of a code-classed line that are text people read.

    Text between ">" and "<" on the line counts (<p>Colour</p>), and so does a
    line with no code syntax on it once {expressions} are removed, such as a
    wrapped line of JSX text. Returns a list of booleans, or None for none.
    """
    keep = [False] * len(line)
    for m in re.finditer(r'>([^<>]*)<', line):
        if line[max(0, m.start() - 1):m.start() + 1] not in ('=>', '->'):
            for j in range(m.start(1), m.end(1)): keep[j] = True
    bare = re.sub(r'\{[^{}]*\}', '', line)
    if bare.strip() and not CODE_PUNCT.search(bare) and '{' not in bare and '}' not in bare:
        keep = [True] * len(line)
    return keep if any(keep) else None

def checkable(path, text):
    """Return the lines of `text` with everything that is not copy blanked out."""
    ext = os.path.splitext(path)[1].lower()
    lines = text.split('\n')
    if ext in STRINGS_ONLY or ext in MARKUP:
        cls = lex(text, ext)
        masked = ''.join(c if (k == 's' or c == '\n') else ' ' for c, k in zip(text, cls))
        if ext in STRINGS_ONLY: return masked.split('\n')
        # Markup: also check the text between tags, but not code tokens such as
        # `let cancelled = false` or `behaviour={...}`.
        code = ''.join(c if (k == 'c' or c == '\n') else ' ' for c, k in zip(text, cls)).split('\n')
        out = masked.split('\n')
        for i, line in enumerate(code):
            keep = markup_text(line)
            if keep: out[i] = ''.join(line[j] if keep[j] else out[i][j] for j in range(len(line)))
        return out
    if ext in HASH_LINES or HASH_NAMES.search(path):
        return ['' if COMMENT.match(l) else l for l in lines]
    return lines

def findings_in(line):
    """Yield (column, uk_word, us_word) for each UK spelling on the line.

    Letters joined to digits or underscores (organisation_id) and words after
    ".", "/", "#", "@" or "$" (theme.colour, /favourites, #colour) are left
    alone; a word right after a \\n, \\t or \\r escape inside a string counts.
    """
    masked = URL.sub(lambda m: ' ' * len(m.group(0)), line)
    for m in TOKEN.finditer(masked):
        word = m.group(2)
        us = WORDS.get(word.lower())
        if not us: continue
        s, e = m.start(2), m.end(2)
        before = masked[s - 1] if s and not m.group(1) else ''
        after = masked[e] if e < len(masked) else ''
        if before and (before.isdigit() or before in '_./#@$'): continue
        if after and (after.isdigit() or after == '_'): continue
        if after == '(' or before == '!': continue  # a function call or a negated flag
        if after == '.' and e + 1 < len(masked) and masked[e + 1].isalnum(): continue  # colour.ts, colour.hex
        # A one-word lowercase or uppercase string is a value, not copy: 'cancelled', "CANCELLED".
        if before and before in '\'"`' and after == before and (word.islower() or word.isupper()): continue
        yield s, word, case_like(word, us)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--base', help='git ref to compare against, e.g. origin/main')
    g.add_argument('--all', action='store_true', help='check every tracked text file')
    ap.add_argument('--fix', action='store_true', help='replace flagged words with the American spelling')
    args = ap.parse_args()

    root = git('rev-parse', '--show-toplevel').decode().strip()
    os.chdir(root)
    globs = load_ignore(root)
    targets = {}
    if args.all:
        for p in git('ls-files', '-z').decode('utf-8', 'replace').split('\0'):
            if p: targets[p] = None  # None = every line
    else:
        for p, n in added_lines(args.base):
            targets.setdefault(p, set()).add(n)

    problems, fixed_files = [], 0
    for path, lines in sorted(targets.items()):
        if ignored(path, globs) or TEST_PATH.search(path) or os.path.islink(path) or not os.path.isfile(path) \
                or not is_text(path): continue
        raw = open(path, encoding='utf-8', errors='replace').read()
        text, view = raw.split('\n'), checkable(path, raw)
        changed = False
        for i, line in enumerate(text, 1):
            if lines is not None and i not in lines: continue
            if INLINE_IGNORE in line or len(NON_ENGLISH.findall(line)) >= 2: continue
            hits = list(findings_in(view[i - 1]))
            for col, uk, us in hits:
                problems.append((path, i, col + 1, uk, us))
            if args.fix and hits:
                for col, uk, us in reversed(hits):
                    line = line[:col] + us + line[col + len(uk):]
                text[i - 1] = line; changed = True
        if changed:
            open(path, 'w', encoding='utf-8').write('\n'.join(text)); fixed_files += 1

    gha = os.environ.get('GITHUB_ACTIONS') == 'true'
    for path, line, col, uk, us in problems:
        msg = f'UK spelling "{uk}": use "{us}" (daily.dev copy is American English).'
        if gha: print(f'::error file={path},line={line},col={col},title=American English::{msg}')
        else: print(f'{path}:{line}:{col}: {msg}')
    if args.fix:
        print(f'Fixed {len(problems)} spelling(s) in {fixed_files} file(s). Review the diff before committing.')
        return 0
    if problems:
        print(f'\n{len(problems)} UK spelling(s) found. Use the American spelling, or add '
              f'"{INLINE_IGNORE}" to the line (quotes, brand names, legal or third-party text). '
              f'Run with --fix to rewrite them.', file=sys.stderr)
        return 1
    print('No UK spellings found.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
