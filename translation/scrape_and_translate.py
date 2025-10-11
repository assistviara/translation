#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
URL/PDFの本文を抽出して DeepL 公式SDKで翻訳し、テキスト/CSV/Parquetに保存。
さらに、翻訳後の日本語本文から 400–600字の要約（主張・根拠・示唆）を生成し、
プロジェクト配下に summary(.txt/.json) を出力できる改良版。

改良点:
- 403時のPlaywrightフォールバックで browser.close() を確実化
- 段落単位で翻訳して英日1:1整合を高める（大型段落は二次分割）
- 軽いリトライ（指数バックオフ）
- logging導入、--dry-run/--source-lang 追加
- ★要約パイプ追加（--project-root / --channel / --basename / --summarize / --summary-max）
"""

from __future__ import annotations

import os
import sys
import re
import json
import time
import logging
import argparse
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.exceptions import HTTPError
from bs4 import BeautifulSoup
import trafilatura
import pandas as pd
import deepl  # 公式SDK
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

# =========================
# 設定・環境変数ロード
# =========================
load_dotenv()
DEEPL_API_KEY = os.getenv("DEEPL_API_KEY")

if not DEEPL_API_KEY:
    print("ERROR: DEEPL_API_KEY が設定されていません。.env を確認してください。")
    sys.exit(1)

# =========================
# ロギング
# =========================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

import yaml

def load_triad_keywords(yaml_path: str | None) -> list[str]:
    """topic.yml から triad_keywords を読み込み、active_contexts を反映"""
    default = [
        "促進","抑制","自由","管理","創造","秩序",
        "試行","実験","探究","不確実性","学習",
        "失敗","許容","観察","リスク"
    ]
    if not yaml_path or not Path(yaml_path).exists():
        return default

    y = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8")) or {}
    tri = y.get("triad_keywords", {})
    base = []
    for k in ("promote_restrain","freedom_control","creation_order","tech_general"):
        base += tri.get("default", {}).get(k, [])

    # overrides の反映
    act = y.get("active_contexts", []) or []
    for name in act:
        ov = tri.get("overrides", {}).get(name, {})
        base += ov.get("add", [])
        for r in ov.get("remove", []):
            try:
                base.remove(r)
            except ValueError:
                pass

    # 重複除去
    seen, out = set(), []
    for w in base:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def report_usage_for_dry_run(extracted_chars: int) -> None:
    """--dry-run 用の使用量レポート（DeepLの残枠と消費見込みを表示）"""
    try:
        translator = deepl.Translator(DEEPL_API_KEY)
        usage = translator.get_usage()  # 文字数は消費しない
        used = usage.character.count or 0
        limit = usage.character.limit or 500000  # 念のためデフォルト
        remaining = max(limit - used, 0)

        pct_of_limit = (extracted_chars / limit) * 100 if limit else 0
        pct_of_remaining = (extracted_chars / remaining) * 100 if remaining else float('inf')

        logging.info("=== DRY-RUN USAGE REPORT ===")
        logging.info("抽出文字数: %d chars", extracted_chars)
        logging.info("DeepL今月の使用: %d / %d chars (残り: %d)", used, limit, remaining)
        logging.info("この記事を翻訳すると: 上限の %.2f%% を使用", pct_of_limit)
        if remaining == 0:
            logging.warning("残枠が0です。翻訳すると失敗します。")
        elif extracted_chars > remaining:
            logging.warning("残枠不足: 必要 %d > 残り %d （%.2f%% 超過）",
                            extracted_chars, remaining, pct_of_remaining - 100)
        else:
            logging.info("残枠OK: 残りの %.2f%% を消費します。", pct_of_remaining)
    except Exception as e:
        logging.warning("使用量の取得に失敗（オフライン/キー権限など）: %s", e)
        logging.info("抽出文字数のみ: %d chars", extracted_chars)

# =========================
# ユーティリティ
# =========================
def fetch_html(url: str, timeout: int = 20) -> str:
    """指定URLのHTMLを取得（403時はPlaywrightでフォールバック）"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    try:
        r = requests.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or r.encoding
        logging.info("Fetched via requests: status=%s len=%s", r.status_code, len(r.text))
        return r.text
    except HTTPError as e:
        if e.response is not None and e.response.status_code == 403:
            logging.warning("403 detected. Fallback to Playwright.")
            return _fetch_html_via_browser(url)
        raise

def _fetch_html_via_browser(url: str) -> str:
    """Playwrightでページを開いてHTMLを取得。article要素があればそれを優先。"""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="en-US")
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            # Cloudflare等の待機
            page.wait_for_timeout(5000)

            article = page.locator("article")
            if article.count() > 0:
                html = f"<article>{article.inner_html()}</article>"
                logging.info("Playwright extracted <article> innerHTML (len=%s)", len(html))
                return html
            html = page.content()
            logging.info("Playwright page.content len=%s", len(html))
            return html
        except PlaywrightTimeout:
            logging.error("Playwright timeout on: %s", url)
            raise
        finally:
            try:
                browser.close()
            except Exception:
                pass

def extract_main_text(html: str, url: str) -> str:
    """本文抽出：まず trafilatura。ダメなら BeautifulSoup で素朴抽出"""
    extracted = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_images=False,
        favor_recall=True,
    )
    if extracted and extracted.strip():
        logging.info("trafilatura extracted chars=%s", len(extracted))
        return extracted.strip()

    # フォールバック（素朴抽出）
    soup = BeautifulSoup(html, "html.parser")
    for bad in soup(["script", "style", "noscript"]):
        bad.extract()
    text = soup.get_text("\n")
    lines = [ln.strip() for ln in text.splitlines()]
    compact = "\n".join([ln for ln in lines if ln])
    logging.info("BeautifulSoup fallback extracted chars=%s", len(compact))
    return compact.strip()

# === PDF抽出ユーティリティ ===
def extract_text_from_pdf(
    pdf_path: str,
    page_from: int | None = None,
    page_to: int | None = None,
    dehyphen: bool = True,
    fix_text: bool = True,
) -> str:
    """
    pdfplumberでPDFのテキストを抽出。
    - page_from/page_to: 1始まりのページ範囲（未指定なら全ページ）
    - dehyphen: 行末ハイフンを除去して行連結（英語PDFの単語分割を修復）
    - fix_text: ftfyで軽い文字修復（任意）
    """
    import pdfplumber

    if page_from is not None and page_from < 1:
        raise ValueError("page_from は1以上を指定してください。")
    if page_to is not None and page_to < 1:
        raise ValueError("page_to は1以上を指定してください。")
    if page_from and page_to and page_from > page_to:
        raise ValueError("page_from は page_to 以下である必要があります。")

    text_parts: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        start = (page_from - 1) if page_from else 0
        end = (page_to) if page_to else len(pdf.pages)
        end = min(end, len(pdf.pages))
        if start >= end:
            raise ValueError("ページ範囲の指定が不正です。")

        for i in range(start, end):
            page = pdf.pages[i]
            t = page.extract_text() or ""
            text_parts.append(t)

    text = "\n".join(text_parts)

    if dehyphen:
        # 行末の '-' + 改行 + 次行の先頭小文字/数字を連結
        text = re.sub(r"-\n(?=[a-z0-9])", "", text, flags=re.IGNORECASE)

    if fix_text:
        try:
            import ftfy
            text = ftfy.fix_text(text)
        except Exception:
            pass

    lines = [ln.rstrip() for ln in text.splitlines()]
    compact = "\n".join(lines).strip()
    return compact

def chunk_text(s: str, max_chars: int = 25000) -> list[str]:
    """DeepL安定圏（~30k目安）に収まるよう約25k文字で分割（改行優先）"""
    s = s.replace("\r\n", "\n")
    chunks, buf = [], []
    size = 0
    for line in s.split("\n"):
        ln = line or ""
        if size + len(ln) + 1 > max_chars:
            chunks.append("\n".join(buf))
            buf, size = [ln], len(ln)
        else:
            buf.append(ln)
            size += len(ln) + 1
    if buf:
        chunks.append("\n".join(buf))
    return chunks

def split_paragraphs(text: str) -> list[str]:
    """空行を落として段落リスト化（英日1:1対応の基礎）"""
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n")]
    return [ln for ln in lines if ln]

def deepl_call_with_retry(translator, text, target_lang, source_lang=None, retries=3, base_sleep=0.5):
    """DeepL呼び出しの軽リトライ（指数バックオフ）"""
    for i in range(retries):
        try:
            if source_lang:
                return translator.translate_text(text, target_lang=target_lang, source_lang=source_lang)
            return translator.translate_text(text, target_lang=target_lang)
        except Exception as e:
            if i == retries - 1:
                raise
            sleep = base_sleep * (2 ** i)
            logging.warning("DeepL call failed (%s). retry in %.1fs [%d/%d]", e.__class__.__name__, sleep, i+1, retries)
            time.sleep(sleep)

def translate_paragraphs(
    paras: list[str],
    target_lang: str = "JA",
    source_lang: str | None = None,
    sleep_sec: float = 0.5,
    max_chars: int = 25000,
) -> list[str]:
    """段落単位で翻訳。大型段落は二次分割して連結。"""
    translator = deepl.Translator(DEEPL_API_KEY)
    outs: list[str] = []
    for idx, p in enumerate(paras, 1):
        time.sleep(sleep_sec)  # レート制限ケア
        if len(p) > max_chars:
            sub_outs = []
            for ch in chunk_text(p, max_chars=max_chars):
                res = deepl_call_with_retry(translator, ch, target_lang, source_lang=source_lang)
                sub_outs.append(res.text)
                time.sleep(sleep_sec)
            outs.append("\n".join(sub_outs))
        else:
            res = deepl_call_with_retry(translator, p, target_lang, source_lang=source_lang)
            outs.append(res.text)
        if idx % 10 == 0:
            logging.info("Translated %d/%d paragraphs", idx, len(paras))
    return outs

def save_outputs(url: str, paras_en: list[str], paras_ja: list[str], out_prefix: str = "output") -> None:
    import os
    from urllib.parse import urlparse

    parsed = urlparse(url)
    # PDF(file://) のときは PDFファイル名の stem を使う
    if parsed.scheme == "file":
        host = Path(parsed.path).stem        # 例: pdf-test
    else:
        host = parsed.netloc.replace(":", "_")

    # 念のためサニタイズ
    host = re.sub(r"[^A-Za-z0-9._-]+", "-", host)
    base = f"{out_prefix}_{host}" if host else out_prefix

    logging.info("save_outputs: cwd=%s base=%s url=%s", os.getcwd(), url, url)

    # 出力パス（絶対）
    ja_path = os.path.abspath(f"{base}.ja.txt")
    csv_path = os.path.abspath(f"{base}.csv")
    parquet_path = os.path.abspath(f"{base}.parquet")

    # 日本語全文
    trans_ja_full = "\n".join(paras_ja)
    with open(ja_path, "w", encoding="utf-8") as f:
        f.write(f"# Source: {url}\n\n")
        f.write(trans_ja_full)

    # 対訳表
    n = min(len(paras_en), len(paras_ja))
    if n == 0:
        df = pd.DataFrame([{"url": url, "paragraph_en": "", "paragraph_ja": ""}])
    else:
        df = pd.DataFrame({"url": [url]*n, "paragraph_en": paras_en[:n], "paragraph_ja": paras_ja[:n]})

    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    try:
        df.to_parquet(parquet_path, index=False)
        logging.info("保存完了: %s / %s / %s", ja_path, csv_path, parquet_path)
    except Exception as e:
        logging.warning("Parquet保存に失敗: %s", e)
        logging.info("保存完了: %s / %s", ja_path, csv_path)

# =========================
# 要約ユーティリティ（新規）
# =========================
TRIAD_KEYWORDS = [
    # 促進/抑制
    "促進","抑制","推進","制限","阻害","加速","ブレーキ",
    # 自由/管理
    "自由","管理","自己決定","ガイドライン","規制","統制","裁量",
    # 創造/秩序
    "創造","秩序","試行","実験","安定","探究","不確実性","学習","失敗","許容","観察","リスク"
]

def _sentence_split(text: str) -> list[str]:
    # 日英混在を想定した素朴な文分割
    text = re.sub(r"\s+", " ", text.strip())
    sents = re.split(r"(?<=[。．！!？\?])\s+|(?<=[\.\?\!])\s+", text)
    return [s.strip() for s in sents if s.strip()]

def _score_sentence(s: str) -> float:
    # 長さペナルティを軽く入れつつ、三軸語彙に重み付け
    base = len(set(re.findall(r"[A-Za-z一-龥ぁ-んァ-ン0-9]+", s)))
    bonus = sum(1 for k in TRIAD_KEYWORDS if k in s)
    for kw in ["ガイドライン","試行","探究","失敗","許容","リスク","観察","管理","自由","創造","秩序"]:
        if kw in s:
            bonus += 1.5
    length_penalty = 0.85 if len(s) > 120 else 1.0
    return (base + bonus*2.0) * length_penalty

def build_summary_body(text_ja: str, max_chars: int = 600) -> str:
    """400–600字を目指す要約（抽出的）。三軸語彙が含まれる文を優先。"""
    sents = _sentence_split(text_ja)
    if not sents:
        return ""
    scored = sorted(sents, key=_score_sentence, reverse=True)
    picked, total = [], 0
    for s in scored:
        if s in picked:
            continue
        if total + len(s) > max_chars:
            if total < 400:
                picked.append(s)
            break
        picked.append(s)
        total += len(s)
        if total >= 420:
            break
    # 原文順に戻す
    order = {s:i for i,s in enumerate(sents)}
    picked_sorted = sorted(picked, key=lambda x: order.get(x, 10**9))
    return "".join(picked_sorted)

def build_summary_structured(text_ja: str) -> dict:
    """主張・根拠・示唆の三点構造（簡易ヒューリスティクス）"""
    sents = _sentence_split(text_ja)[:30]
    claim = next((s for s in sents if any(k in s for k in ["べき","必要","重要","求められる","すべき"])) , (sents[0] if sents else ""))
    grounds = [s for s in sents if any(k in s for k in ["理由","根拠","背景","データ","報告","方針","ガイドライン","調査","研究","証拠","資料"])]
    implication = next((s for s in reversed(sents) if any(k in s for k in ["示唆","になる","につながる","方向","可能","望ましい"])), (sents[-1] if sents else ""))
    return {
        "claim": claim,
        "grounds": grounds[:3],
        "implication": implication
    }

def save_summary_bundle(
    project_root: str,
    channel: str,
    basename: str,
    url_or_file: str,
    full_ja: str,
    full_en: str,
    max_chars: int = 600
) -> None:
    base = Path(project_root)
    if channel not in ("ext","jp"):
        raise ValueError("--channel は ext か jp を指定してください。")
    root = base / ("ext_sources" if channel=="ext" else "jp_sources")
    (root / "summary").mkdir(parents=True, exist_ok=True)

    summary_txt = build_summary_body(full_ja, max_chars=max_chars)
    structured = build_summary_structured(full_ja)

    # .txt（要約本文）
    (root / "summary" / f"{basename}.txt").write_text(summary_txt, encoding="utf-8")

    # .json（構造化＋メタ）
    meta = {
        "source": url_or_file,
        "channel": channel,
        "basename": basename,
        "length_full_ja": len(full_ja),
        "length_full_en": len(full_en),
        "length_summary": len(summary_txt),
        "triad_bias": TRIAD_KEYWORDS,
        "structured": structured
    }
    (root / "summary" / f"{basename}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    logging.info("要約保存: %s / %s / summary/%s.(txt|json)", project_root, channel, basename)

# =========================
# メイン処理
# =========================
def run(
    url: str | None = None,
    out_prefix: str = "output",
    target_lang: str = "JA",
    source_lang: str | None = None,
    sleep_sec: float = 0.5,
    max_chars: int = 25000,
    dry_run: bool = False,
    pdf_path: str | None = None,
    page_from: int | None = None,
    page_to: int | None = None,
    # 追加：要約/プロジェクト出力
    project_root: str | None = None,
    channel: str | None = None,            # "ext" or "jp"
    basename: str | None = None,
    summarize: bool = False,
    summary_max: int = 600,
) -> None:

    # 入力分岐：URL か PDF（どちらか必須）
    if not url and not pdf_path:
        logging.error("URL か PDFファイルのどちらかを指定してください。")
        sys.exit(1)
    if url and pdf_path:
        logging.error("URL と PDF を同時に指定することはできません。片方にしてください。")
        sys.exit(1)

    # 取得 & 抽出
    if pdf_path:
        try:
            plain = extract_text_from_pdf(pdf_path, page_from=page_from, page_to=page_to)
        except Exception as e:
            logging.error("PDF抽出に失敗: %s", e)
            sys.exit(1)

        if not plain.strip():
            logging.error("PDFからテキストを抽出できませんでした（スキャンPDFの可能性）。OCRを検討してください。")
            sys.exit(1)

        url_for_save = Path(pdf_path).resolve().as_uri()  # file:///...
        logging.info("PDF mode: out_prefix=%s url_for_save=%s", out_prefix, url_for_save)

        if out_prefix == "output":
            stem = os.path.splitext(os.path.basename(pdf_path))[0]
            out_prefix = stem

    else:
        try:
            html = fetch_html(url)
        except Exception as e:
            logging.error("HTML取得に失敗: %s", e)
            sys.exit(1)

        plain = extract_main_text(html, url)
        if not plain:
            logging.error("本文が抽出できませんでした。")
            sys.exit(1)
        url_for_save = url

    # 段落化
    paras_en = split_paragraphs(plain)
    logging.info("Paragraphs EN: %d (chars=%d)", len(paras_en), len(plain))

    # DRY-RUN
    if dry_run:
        report_usage_for_dry_run(extracted_chars=len(plain))
        logging.info("--dry-run 指定のため翻訳・保存は行いません。")
        return

    # 翻訳
    try:
        paras_ja = translate_paragraphs(
            paras_en, target_lang=target_lang, source_lang=source_lang,
            sleep_sec=sleep_sec, max_chars=max_chars
        )
    except Exception as e:
        logging.error("翻訳に失敗: %s", e)
        sys.exit(1)

    # 保存（対訳/全文）
    try:
        save_outputs(url_for_save, paras_en, paras_ja, out_prefix=out_prefix)
    except Exception as e:
        logging.error("保存処理に失敗: %s", e)
        sys.exit(1)

    # --- 要約出力（任意） ---
    if summarize:
        full_ja = "\n".join(paras_ja)
        full_en = "\n".join(paras_en)

        # basename 推定（引数優先 → URLホスト/ファイルstem）
        if basename:
            base = basename
        else:
            parsed = urlparse(url_for_save)
            if parsed.scheme == "file":
                base = Path(parsed.path).stem
            else:
                base = (parsed.netloc or "source").replace(":", "_")

        if project_root and channel:
            try:
                save_summary_bundle(
                    project_root=project_root,
                    channel=channel,
                    basename=base,
                    url_or_file=url_for_save,
                    full_ja=full_ja,
                    full_en=full_en,
                    max_chars=summary_max
                )
            except Exception as e:
                logging.warning("要約保存に失敗: %s", e)
        else:
            logging.info("要約出力をスキップ（--project-root と --channel が必要）")

def main():
    parser = argparse.ArgumentParser(description="Scrape/Translate (URL or PDF) with DeepL + Summarize.")

    # 入力
    parser.add_argument("--url", help="対象URL（PDF利用時は不要）")
    parser.add_argument("--pdf", dest="pdf_path", help="翻訳したいPDFファイルのパス")
    parser.add_argument("--out-prefix", default="output", help="出力ファイルの接頭辞（省略可）")

    # DeepL
    parser.add_argument("--target-lang", default="JA", help="DeepLターゲット言語（例: JA, EN-US など）")
    parser.add_argument("--source-lang", default=None, help="DeepLのソース言語（例: EN, DE など）。未指定で自動判定")
    parser.add_argument("--sleep", type=float, default=0.5, help="DeepL呼び出し間のsleep秒")
    parser.add_argument("--max-chars", type=int, default=25000, help="DeepL送信チャンクの最大文字数")
    parser.add_argument("--dry-run", action="store_true", help="抽出のみ（翻訳・保存なし）")

    # PDF
    parser.add_argument("--page-from", type=int, default=None, help="抽出開始ページ（1始まり）")
    parser.add_argument("--page-to", type=int, default=None, help="抽出終了ページ（1始まり、含む）")

    # ★ 要約/プロジェクト出力
    parser.add_argument("--project-root", default=None, help="プロジェクトのルート（例: projects/2025-10-10_不確実性を恐れる国、日本）")
    parser.add_argument("--channel", choices=["ext","jp"], default=None, help="海外: ext / 日本: jp")
    parser.add_argument("--basename", default=None, help="summary出力のベース名（未指定ならURLホスト/ファイル名）")
    parser.add_argument("--summarize", action="store_true", help="翻訳結果から要約(.txt)と構造化(.json)を生成")
    parser.add_argument("--summary-max", type=int, default=600, help="要約の最大文字数（既定600）")

    parser.add_argument(
    "--topic-yaml",
    default=None,
    help="triad_keywords を含む topic.yml のパス"
)


    args = parser.parse_args()

    # --- triad_keywords を topic.yml からロードして反映 ---
    try:
        triad_words = load_triad_keywords(args.topic_yaml)
        if triad_words:
            global TRIAD_KEYWORDS
            TRIAD_KEYWORDS = triad_words
            logging.info("triad_keywords loaded from %s (size=%d)", args.topic_yaml, len(triad_words))
    except Exception as e:
        logging.warning(
            "triad_keywords のロードに失敗しました（デフォルトを使用）: %s",
            e
            )

    run(
        url=args.url,
        out_prefix=args.out_prefix,
        target_lang=args.target_lang,
        source_lang=args.source_lang,
        sleep_sec=args.sleep,
        max_chars=args.max_chars,
        dry_run=args.dry_run,
        pdf_path=args.pdf_path,
        page_from=args.page_from,
        page_to=args.page_to,
        project_root=args.project_root,
        channel=args.channel,
        basename=args.basename,
        summarize=args.summarize,
        summary_max=args.summary_max,
    )

if __name__ == "__main__":
    main()
