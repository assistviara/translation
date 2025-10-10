#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
create_project_structure.py

使い方:
  python create_project_structure.py "不確実性を恐れる国、日本"
  python create_project_structure.py "タイトル" --base-dir . --date 2025-10-10 --projects-root projects

このスクリプトは、翻訳/分析ワークフロー用のプロジェクト雛形を生成します:

projects/
  YYYY-MM-DD_タイトル/
    topic.yml
    README.md
    ext_sources/
      raw/
      summary/
    jp_sources/
      raw/
      summary/
    packets/
    drafts/
    media/
"""

import argparse
from datetime import datetime
from pathlib import Path
import re
import sys

# ---------- helpers ----------

def make_folder_name(date_str: str, title: str) -> str:
    """日付とタイトルからフォルダ名を作成（危険文字のみ置換）"""
    safe_title = re.sub(r'[\\/:*?"<>|]', '_', title).strip()
    safe_title = re.sub(r'\s+', '_', safe_title)
    return f"{date_str}_{safe_title}"

def make_slug(date_str: str, title: str) -> str:
    """slug 用ID（必要最小限のクレンジング）"""
    t = title.strip()
    t = re.sub(r'\s+', '_', t)
    t = re.sub(r'[\\/:*?"<>|#]', '', t)
    return f"{date_str}_{t}"

def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")

def build_topic_yaml(slug: str, title: str) -> str:
    """依存ライブラリなしでYAMLテキストを生成"""
    now = datetime.now().isoformat(timespec="seconds")
    return (
f"""slug: {slug}
title: {title}
persona_fit: 30〜40代・制度内で働く層／自立志向／閉塞感
thesis: 日本は不確実性を避ける設計に偏り、結果として呼吸を失っているのでは？
angles:
  - 壁の中: 政策のKPIと「量」の言語
  - 壁の外: 参加格差・アクセス障壁・価値再構成の言語
deliverables:
  - youtube_script
  - short_summary
  - source_list
created_at: {now}
"""
    )

# ---------- main ----------

def main():
    parser = argparse.ArgumentParser(description="翻訳/分析プロジェクトの雛形を作成します。")
    parser.add_argument("title", help="プロジェクトのタイトル（例：不確実性を恐れる国、日本）")
    parser.add_argument(
        "--base-dir",
        default=str(Path(__file__).parent),
        help="ベースディレクトリ（既定: このスクリプトのあるフォルダ）",
    )
    parser.add_argument("--date", default=None, help="日付（YYYY-MM-DD）。未指定なら今日。")
    parser.add_argument("--projects-root", default="projects", help="親ディレクトリ名（既定: projects）")
    args = parser.parse_args()

    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    folder_name = make_folder_name(date_str, args.title)
    slug = make_slug(date_str, args.title)

    base = Path(args.base_dir).resolve()
    project_root = base / args.projects_root / folder_name

    # サブフォルダ
    subdirs = [
        "ext_sources/raw",
        "ext_sources/summary",
        "jp_sources/raw",
        "jp_sources/summary",
        "packets",
        "drafts",
        "media",
    ]
    for s in subdirs:
        (project_root / s).mkdir(parents=True, exist_ok=True)
        # Gitに空ディレクトリを残したい場合
        (project_root / s / ".gitkeep").write_text("", encoding="utf-8")

    # topic.yml
    topic_path = project_root / "topic.yml"
    write_file(topic_path, build_topic_yaml(slug, args.title))

    # README
    readme = f"""# {args.title}

プロジェクト作成日時: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

## 構成
- `topic.yml` … テーマのメタデータ（角度・成果物の種別）
- `ext_sources/` … 海外ソース（raw=原文／summary=要約）
- `jp_sources/` … 国内ソース（raw=原文／summary=要約）
- `packets/` … 対比パケット（JSON/MD）
- `drafts/` … 台本・記事草稿
- `media/` … 画像・BGMなど

## 次の一手（運用メモ）
1) 海外サイトURL→ `ext_sources/raw/` に .txt で保存
2) DeepL翻訳→ `ext_sources/summary/` に要点保存
3) 国内資料→ `jp_sources/` に保存
4) 対比パケット（JSON/MD）→ `packets/`
5) GPTsへ `topic.yml` と `packets/` を渡して構成・台本化
"""
    write_file(project_root / "README.md", readme)

    # 完了出力
    print("✅ Project created")
    print(f"  Base: {base}")
    print(f"  Path: {project_root}")
    print(f"  topic.yml: {topic_path}")
    print("  Subfolders:")
    for s in subdirs:
        print(f"   - {s}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
