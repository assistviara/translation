# 不確実性を恐れる国、日本

プロジェクト作成日時: 2025-10-10 10:17:39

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
