from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


TEXT_FILE_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json"}


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a YAML mapping")
    return data


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON object")
    return data


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.dump(data, fh, default_flow_style=False, sort_keys=False, allow_unicode=True)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _page_id(number: int) -> str:
    return f"page-{number:03d}"


def _section_id(number: int) -> str:
    return f"section-{number:03d}"


def _replace_known_page_refs(text: str, page_map: dict[str, str]) -> str:
    for old_page_id, new_page_id in page_map.items():
        text = text.replace(old_page_id, new_page_id)
    return text


def _replace_frontmatter_section_id(text: str, section_id: str) -> str:
    if not text.startswith("---\n"):
        return text

    parts = text.split("---\n", 2)
    if len(parts) != 3:
        return text

    frontmatter = parts[1].splitlines()
    rewritten = []
    replaced = False
    for line in frontmatter:
        if line.startswith("section_id:"):
            rewritten.append(f"section_id: {section_id}")
            replaced = True
        else:
            rewritten.append(line)

    if not replaced:
        rewritten.append(f"section_id: {section_id}")

    return "---\n" + "\n".join(rewritten) + "\n---\n" + parts[2]


def _transform_value(value: Any, page_map: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _replace_known_page_refs(value, page_map)
    if isinstance(value, list):
        return [_transform_value(item, page_map) for item in value]
    if isinstance(value, dict):
        return {key: _transform_value(item, page_map) for key, item in value.items()}
    return value


def _copy_text_file(src: Path, dst: Path, page_map: dict[str, str], section_id: str | None = None) -> None:
    text = src.read_text(encoding="utf-8")
    text = _replace_known_page_refs(text, page_map)
    if section_id is not None and src.suffix.lower() == ".md":
        text = _replace_frontmatter_section_id(text, section_id)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")


def _copy_asset_tree(src: Path, dst: Path, page_map: dict[str, str]) -> None:
    if not src.exists():
        return
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if item.suffix.lower() in TEXT_FILE_SUFFIXES:
            _copy_text_file(item, target, page_map)
        else:
            shutil.copy2(item, target)


def _sum_numeric_stats(metadatas: list[dict[str, Any]]) -> dict[str, Any]:
    combined: dict[str, Any] = {}
    for metadata in metadatas:
        stats = metadata.get("crawl_stats", {})
        if not isinstance(stats, dict):
            continue
        for key, value in stats.items():
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                combined[key] = combined.get(key, 0) + value
    return combined


def _single_value_or_list(values: list[Any]) -> Any:
    unique = []
    for value in values:
        if value not in unique:
            unique.append(value)
    return unique[0] if len(unique) == 1 else unique


def merge_repositories(source_roots: list[Path], output_root: Path, *, force: bool = False) -> None:
    if output_root.exists():
        if not force:
            raise FileExistsError(f"Output repository already exists: {output_root}")
        shutil.rmtree(output_root)

    output_root.mkdir(parents=True)
    for relative_dir in ("content", "enriched_content", "master/content", "assets", "page_artifacts"):
        (output_root / relative_dir).mkdir(parents=True, exist_ok=True)

    source_metadatas: list[dict[str, Any]] = []
    source_manifests: list[dict[str, Any]] = []
    aggregate_sections: list[dict[str, Any]] = []
    aggregate_pages: list[dict[str, Any]] = []

    next_page_number = 1
    next_section_number = 1

    for source_root in source_roots:
        metadata = _read_yaml(source_root / "metadata.yaml")
        index = _read_yaml(source_root / "index.yaml")
        manifest = _read_json(source_root / "confluence_manifest.json")

        source_metadatas.append(metadata)
        source_manifests.append(manifest)

        pages = manifest.get("pages", [])
        if not isinstance(pages, list):
            raise ValueError(f"{source_root / 'confluence_manifest.json'} has no pages list")

        page_map: dict[str, str] = {}
        for page in pages:
            if not isinstance(page, dict):
                continue
            old_repo_page_id = str(page.get("repo_page_id", "")).strip()
            if not old_repo_page_id:
                continue
            page_map[old_repo_page_id] = _page_id(next_page_number)
            next_page_number += 1

        if not page_map:
            continue

        section_id = _section_id(next_section_number)
        next_section_number += 1

        for section in index.get("sections", []):
            if not isinstance(section, dict):
                continue
            rewritten = _transform_value(section, page_map)
            rewritten["id"] = section_id
            rewritten["source_repository"] = source_root.name
            aggregate_sections.append(rewritten)

        for page in pages:
            if not isinstance(page, dict):
                continue
            old_repo_page_id = str(page.get("repo_page_id", "")).strip()
            new_repo_page_id = page_map.get(old_repo_page_id)
            if not new_repo_page_id:
                continue

            rewritten_page = _transform_value(page, page_map)
            rewritten_page["repo_page_id"] = new_repo_page_id
            rewritten_page["section_id"] = section_id
            rewritten_page["source_repository"] = source_root.name
            aggregate_pages.append(rewritten_page)

            for directory in ("content", "enriched_content", "master/content"):
                src_file = source_root / directory / f"{old_repo_page_id}.md"
                if src_file.exists():
                    _copy_text_file(
                        src_file,
                        output_root / directory / f"{new_repo_page_id}.md",
                        page_map,
                        section_id,
                    )

            _copy_asset_tree(
                source_root / "assets" / old_repo_page_id,
                output_root / "assets" / new_repo_page_id,
                page_map,
            )

            artifact_src = source_root / "page_artifacts" / f"{old_repo_page_id}.json"
            if artifact_src.exists():
                artifact_data = _transform_value(_read_json(artifact_src), page_map)
                _write_json(output_root / "page_artifacts" / f"{new_repo_page_id}.json", artifact_data)

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    total_pages = len(aggregate_pages)
    site_name = _single_value_or_list([m.get("site_name", "") for m in source_metadatas])
    base_url = _single_value_or_list([m.get("base_url", "") for m in source_metadatas])
    space_key = _single_value_or_list([
        (m.get("crawl_config") or {}).get("space_key", "")
        for m in source_metadatas
        if isinstance(m.get("crawl_config"), dict)
    ])

    aggregate_metadata = {
        "site_name": site_name if isinstance(site_name, str) else "Merged Confluence Repository",
        "base_url": base_url if isinstance(base_url, str) else "",
        "generated_at": generated_at,
        "total_pages": total_pages,
        "crawl_config": {
            "source": "merged-local-confluence-repos",
            "input_repositories": [root.name for root in source_roots],
            "space_key": space_key,
            "original_crawl_configs": [m.get("crawl_config", {}) for m in source_metadatas],
        },
        "crawl_stats": {
            **_sum_numeric_stats(source_metadatas),
            "source_repositories": len(source_roots),
            "merged_pages": total_pages,
        },
    }

    aggregate_index = {
        "site_name": aggregate_metadata["site_name"],
        "base_url": aggregate_metadata["base_url"],
        "generated_at": generated_at,
        "total_pages": total_pages,
        "sections": aggregate_sections,
    }

    aggregate_manifest = {
        "generated_at": generated_at,
        "space_key": space_key,
        "source_repositories": [root.name for root in source_roots],
        "pages": aggregate_pages,
        "stats": {
            "pages_written": total_pages,
            "source_repositories": len(source_roots),
            **{
                key: sum(
                    manifest.get("stats", {}).get(key, 0)
                    for manifest in source_manifests
                    if isinstance(manifest.get("stats"), dict)
                )
                for key in (
                    "new_pages_written",
                    "pages_reused",
                    "images_processed",
                    "enriched_pages_written",
                    "enriched_pages_failed",
                )
            },
        },
    }

    _write_yaml(output_root / "metadata.yaml", aggregate_metadata)
    _write_yaml(output_root / "index.yaml", aggregate_index)
    _write_json(output_root / "confluence_manifest.json", aggregate_manifest)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge local Confluence repositories into one QA-ready repo.")
    parser.add_argument("sources", nargs="+", type=Path, help="Source repository directories")
    parser.add_argument("--output", type=Path, required=True, help="Output repository directory")
    parser.add_argument("--force", action="store_true", help="Replace the output repository if it already exists")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    merge_repositories(args.sources, args.output, force=args.force)
    print(f"Merged {len(args.sources)} repositories into {args.output}")


if __name__ == "__main__":
    main()
