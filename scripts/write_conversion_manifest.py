#!/usr/bin/env python3
"""Write an atomic, source/config/toolchain manifest for one conversion."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from semantic_contract import strict_json_read


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def tool_version(executable: Path) -> str | None:
    try:
        result = subprocess.run(
            [str(executable), '--version'], check=False,
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or result.stderr).strip()
    return text.splitlines()[0] if text else None


def digest_or_none(value: str | None) -> str | None:
    if not value:
        return None
    path = Path(value).resolve()
    return sha256(path) if path.is_file() else None


def publish_projection(data, staged, output, manifest):
    """Publish verified output without replacing older files or a racing writer."""
    import shutil

    def publish(path, source):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".verified-", delete=False) as tmp:
            temp_path = Path(tmp.name)
            try:
                if isinstance(source, bytes):
                    tmp.write(source)
                else:
                    with source.open("rb") as inp:
                        shutil.copyfileobj(inp, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
                if not isinstance(source, bytes) and sha256(temp_path) != data["artifact"]["sha256"]:
                    raise ValueError("changed staged conversion")
                os.link(temp_path, path)
                return os.fstat(tmp.fileno())
            finally:
                temp_path.unlink(missing_ok=True)

    if output.resolve() == manifest.resolve():
        raise ValueError("output and manifest must be separate")
    data["artifact"]["path"] = str(output.resolve())
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    stamp = publish(output, staged)
    try:
        publish(manifest, payload)
    except (OSError, ValueError):
        # The only removable artifact is the exact inode just created here.
        if output.exists() and os.path.samestat(output.lstat(), stamp):
            output.unlink()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--input-config', type=Path)
    parser.add_argument('--dependencies', type=Path)
    parser.add_argument('--bibliography', type=Path)
    parser.add_argument('--csl', type=Path)
    parser.add_argument('--article-number-projection', type=Path)
    parser.add_argument('--publish-projected-docx', type=Path)
    parser.add_argument('--pandoc', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True)
    args = parser.parse_args(argv)

    sources = {
        'tex': args.input.resolve(),
        'config': args.config.resolve(),
        'input_config': args.input_config.resolve() if args.input_config else None,
        'bibliography': args.bibliography.resolve() if args.bibliography else None,
        'csl': args.csl.resolve() if args.csl else None,
    }
    data = {
        'schema_version': '1.0',
        'pipeline': 'thesis-forge',
        'citation_mode': 'citeproc' if args.bibliography else 'legacy-bbl-or-none',
        'sources': {
            key: {'path': str(path), 'sha256': sha256(path)} if path is not None and path.is_file() else None
            for key, path in sources.items()
        },
        'toolchain': {
            'python': {'path': str(args.python.resolve()), 'version': tool_version(args.python)},
            'pandoc': {'path': str(args.pandoc.resolve()), 'version': tool_version(args.pandoc)},
        },
        'artifact': {
            'path': str(args.output.resolve()),
            'sha256': sha256(args.output.resolve()),
        },
    }
    if bool(args.article_number_projection) != bool(args.publish_projected_docx):
        parser.error("projected conversion must stage the document and manifest together")
    if args.dependencies is not None:
        try:
            data['source_dependencies'] = strict_json_read(args.dependencies)
        except (OSError, ValueError) as exc:
            raise ValueError(f'cannot read source dependency manifest: {exc}') from exc

    if args.article_number_projection:
        from article_number_projection import attach_projection
        try:
            attach_projection(data, args.article_number_projection)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error(f"projected output verification failed: {exc}")
    if args.publish_projected_docx:
        publish_projection(data, args.output, args.publish_projected_docx, args.manifest)
        print(str(args.manifest.resolve()))
        return 0

    manifest = args.manifest.resolve()
    manifest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f'.{manifest.name}-', suffix='.tmp', dir=str(manifest.parent)
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temp_path, manifest)
    finally:
        temp_path.unlink(missing_ok=True)
    print(str(manifest))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
