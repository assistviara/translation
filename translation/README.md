# DeeplのAPIとNotebookLMでの音声化

---

# 📘 Scribbr記事 翻訳＆学習フロー（DeepL API × NotebookLM）

## 1. 翻訳コードの実行

```powershell
(.venv) PS C:\Users\knigh\Documents\transtation> python scrape_and_translate.py "https://www.scribbr.com/methodology/data-collection/" scribbr JA --source-lang EN
```

* `"URL"`：学習したい記事
* `scribbr`：出力ファイル名のプレフィックス
* `JA`：日本語に翻訳
* `--source-lang EN`：原文が英語だと明示（誤判定防止）

👉 出力されるファイル：

* `scribbr.ja.txt`（全文翻訳）
* `scribbr.csv`（段落ごとの英日対応表）
* `scribbr.parquet`（データ分析用）

---

## 2. 翻訳結果を確認

### a) 日本語でざっと読む

```powershell
notepad scribbr.ja.txt
```

### b) 英語と日本語を見比べる

```python
import pandas as pd
df = pd.read_csv("scribbr.csv")
print(df.head())
```

---

## 3. NotebookLMで音声化（学習用途）

1. `scribbr.ja.txt` をアップロード
2. NotebookLMに指示する：

   * 「この記事を要約して音声化してください」
   * 「セクションごとに説明して」

👉 翻訳記事を聴きながら理解できる。

---

## 4. 発展的な使い方（オプション）

* CSVをNotebookLMに読み込ませて
  **「英語と日本語を照合しながらクイズを出して」** → 英語学習に最適

* ParquetをPythonで読み込み、
  **用語出現頻度を数える** → 翻訳の統計分析も可能

---

## 5. 注意点

* **横流し配信（全文公開朗読）はNG**（著作権違反の恐れ）
* **学習用途なら自由に利用OK**
* 公開するなら要約＋出典明示で運用すること

---

# 🌐 翻訳コマンド チートシート

DeepL API を使った **PDF / Webページ翻訳** の操作まとめ。
（※ `--dry-run` を付けると翻訳せず抽出のみ確認できます）

---

## 📘 PDF の翻訳

```bash
# 翻訳実行
python scrape_and_translate.py --pdf "ファイル名.pdf" --out-prefix 出力名 --target-lang JA --source-lang EN

# 例：
python scrape_and_translate.py --pdf ".\pdf-test.pdf" --out-prefix testpdf --target-lang JA --source-lang EN
```

👉 出力ファイル例

* `testpdf_xxx.csv`
* `testpdf_xxx.ja.txt`
* `testpdf_xxx.parquet`

---

## 🌍 Webページの翻訳

```bash
# 翻訳実行
python scrape_and_translate.py --url "URL" --out-prefix 出力名 --target-lang JA --source-lang EN

# 例：
python scrape_and_translate.py --url "https://en.wikipedia.org/wiki/Example.com" --out-prefix testurl --target-lang JA --source-lang EN
```

---

## 🛠 主なオプション

* `--out-prefix` : 出力ファイル名の頭に付ける名前
* `--target-lang JA` : 翻訳後の言語（例：日本語）
* `--source-lang EN` : 翻訳元の言語（例：英語）
* `--dry-run` : 翻訳せず、抽出テキストのみ確認
* `--page-from N --page-to M` : PDF のページ範囲を指定

---

📌 覚え方のコツ

* **PDFなら `--pdf`**
* **Webなら `--url`**
* あとは共通で `--out-prefix`, `--target-lang`, `--source-lang`
