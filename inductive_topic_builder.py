#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
inductive_topic_builder.py

帰納的に「海外 vs 日本」の語りの差分を可視化し、
- 偏り語（対照ログオッズ）
- パターンマップ（促進/抑制, 自由/管理, 創造/秩序）
- emerging_thesis（自動生成の仮説）
- 骨子アウトライン（台本/エッセイ用）
- 内省プロンプト（視聴者の一歩）
を自動生成。

Janome（任意）・scikit-learn（任意）が無くても動くライト版。
"""

from pathlib import Path
from collections import Counter
from datetime import datetime
import argparse, json, math, re, csv, yaml

# --- オプション依存（無ければ graceful degrade） ---
try:
    from janome.tokenizer import Tokenizer
    JANOME = Tokenizer()
except Exception:
    JANOME = None

try:
    from sklearn.feature_extraction.text import TfidfVectorizer  # 使っていないが将来拡張で使用
    SKLEARN_OK = True
except Exception:
    SKLEARN_OK = False

# ----------------- 設定 -----------------
LEXICONS = {
    "promote": ["adopt", "trial", "pilot", "experiment", "embrace", "open", "explore", "co-create",
                "導入", "試行", "実験", "共創", "活用", "推進", "促進"],
    "restrain": ["ban", "restrict", "risk", "privacy", "violation", "prohibit", "compliance",
                 "禁止", "規制", "慎重", "懸念", "違反", "統制", "管理"],
    "freedom": ["open", "permissionless", "decentralized", "agency", "bottom-up", "autonomy",
                "自由", "自律", "現場", "分散", "当事者"],
    "control": ["policy", "guideline", "procedure", "top-down", "mandate", "governance",
                "方針", "指針", "手続", "ルール", "上意下達", "ガバナンス"],
    "creation": ["create", "imagine", "innovate", "prototype", "compose", "design",
                 "創造", "創作", "設計", "プロトタイプ", "試作", "アイデア"],
    "order": ["standardize", "harmonize", "optimize", "secure", "compliance",
              "標準化", "最適化", "整合", "秩序", "保全", "順守"]
}

STOP = set("""
the of and to a in for on with as is are was were be by it this that from at or an
""".split()) | set("・（）()、。…「」『』—-".split())

JP_STOP = set("""
する した して している してい していく してきた できる なる なり いる ある こと もの よう
ため など による に対して について また 一方 これ それ どれ この その あの
私 僕 我々 我 です ます ました ません だっ だった では でも から まで へ に の を が と や
及び 又は なら ならば そして しかし ただし なお または 及び ならびに
""".split())
STOP |= JP_STOP


# ----------------- ユーティリティ -----------------
def read_texts(folder: Path):
    docs = []
    if not folder.exists():
        return docs
    for p in sorted(folder.glob("*.txt")):
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            txt = p.read_text(encoding="cp932", errors="ignore")
        docs.append((p.name, txt))
    return docs

def normalize(text: str) -> str:
    t = text.lower()
    t = re.sub(r"\s+", " ", t).strip()
    return t

def tokenize(text: str):
    t = normalize(text)
    toks = []
    # 英語
    toks += [w for w in re.findall(r"[a-zA-Z][a-zA-Z\-]+", t) if (w not in STOP and len(w) >= 3)]
    # 日本語
    jp_chunks = re.findall(r"[ぁ-んァ-ヶ一-龠々ー]{2,}", t)

    if JANOME:
        keep_pos = {"名詞", "動詞", "形容詞", "形容動詞"}  # 主要語のみ
        for ch in jp_chunks:
            for token in JANOME.tokenize(ch):
                pos = token.part_of_speech.split(",")[0]
                if pos not in keep_pos:
                    continue
                base = token.base_form if token.base_form != "*" else token.surface
                # 1文字・助詞助動詞・記号的なものを除外
                if not base or base in STOP or len(base) < 2:
                    continue
                # 長音のみ/半端カタカナ除外
                if re.fullmatch(r"ー+", base):
                    continue
                toks.append(base)
    else:
        # フォールバック（なるべくノイズを抑える）：3-gram
        for ch in jp_chunks:
            toks.extend([ch[i:i+3] for i in range(len(ch)-2)])
    return toks


def log_odds(counter_A, counter_B, alpha=0.01):
    vocab = set(counter_A) | set(counter_B)
    nA = sum(counter_A.values())
    nB = sum(counter_B.values())
    scores = {}
    for w in vocab:
        a = counter_A[w] + alpha
        b = counter_B[w] + alpha
        pA = a / (nA + alpha*len(vocab))
        pB = b / (nB + alpha*len(vocab))
        scores[w] = math.log(pA/(1-pA+1e-12)) - math.log(pB/(1-pB+1e-12))
    return scores

def score_lexicon(tokens, lexicon):
    bag = Counter(tokens)
    return sum(bag[w] for w in lexicon)

def axes_delta(scores_dict):
    """三軸の差分（正:左側優勢/負:右側優勢）"""
    return {
        "促進-抑制": scores_dict["promote"] - scores_dict["restrain"],
        "自由-管理": scores_dict["freedom"] - scores_dict["control"],
        "創造-秩序": scores_dict["creation"] - scores_dict["order"],
    }

def axis_label(delta_val, pos, neg):
    if delta_val > 1:
        return f"強い{pos}"
    elif delta_val > 0:
        return pos
    elif delta_val < -1:
        return f"強い{neg}"
    elif delta_val < 0:
        return neg
    else:
        return "拮抗"

def soft_join(lst, k=5):
    return ", ".join(lst[:k])

def is_clean_token(w: str) -> bool:
    # 英語は3文字以上、記号なし
    if re.fullmatch(r"[a-zA-Z\-]+", w):
        return (w not in STOP) and len(w) >= 3
    # 日本語は2文字以上、長音のみ等は除外
    if re.fullmatch(r"[ぁ-んァ-ヶ一-龠々ー]+", w):
        if len(w) < 2:
            return False
        if re.fullmatch(r"ー+", w):
            return False
        return (w not in STOP)
    return False

def top_examples_from_log_odds(pairs, k=5):
    """
    pairs: list[(term, score)]
    上位から is_clean_token を満たす語を最大 k 個採用。
    """
    ex = []
    for w, _ in pairs:
        if is_clean_token(w):
            ex.append(w)
        if len(ex) >= k:
            break
    return ", ".join(ex) if ex else "（該当少）"


# ----------------- メイン -----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=Path(__file__).parent, type=Path,
                    help="ベースディレクトリ（このスクリプトのあるフォルダ推奨）")
    ap.add_argument("--project", required=True,
                    help="プロジェクト（例：2025-10-10_不確実性を恐れる国、日本）")
    args = ap.parse_args()

    proj = args.base / "projects" / args.project
    ext_dir = proj / "ext_sources" / "summary"
    jp_dir  = proj / "jp_sources" / "summary"
    out_packets = proj / "packets"
    out_drafts  = proj / "drafts"
    out_packets.mkdir(parents=True, exist_ok=True)
    out_drafts.mkdir(parents=True, exist_ok=True)

    ext_docs = read_texts(ext_dir)
    jp_docs  = read_texts(jp_dir)

    if not ext_docs and not jp_docs:
        print("要約テキストが見つかりません。summary/*.txt を配置してください。")
        return

    # トークン化
    ext_tok_docs = [(name, tokenize(txt)) for name, txt in ext_docs]
    jp_tok_docs  = [(name, tokenize(txt)) for name, txt in jp_docs]

    # 集計
    ext_counts = Counter()
    for _, toks in ext_tok_docs:
        ext_counts.update(toks)
    jp_counts = Counter()
    for _, toks in jp_tok_docs:
        jp_counts.update(toks)

    # 対照ログオッズ
    lo = log_odds(ext_counts, jp_counts)
    top_ext = sorted(lo.items(), key=lambda x: x[1], reverse=True)[:40]
    top_jp  = sorted(lo.items(), key=lambda x: x[1])[:40]

    # パターンマップ
    def lexicon_scores(tok_docs):
        all_toks = []
        for _, toks in tok_docs:
            all_toks.extend(toks)
        return {k: score_lexicon(all_toks, v) for k, v in LEXICONS.items()}

    ext_lex = lexicon_scores(ext_tok_docs) if ext_tok_docs else {k:0 for k in LEXICONS}
    jp_lex  = lexicon_scores(jp_tok_docs)  if jp_tok_docs  else {k:0 for k in LEXICONS}

    # ---- mk_thesis（ここで必要変数を閉じる） ----
    def mk_thesis():
        ext_delta = axes_delta(ext_lex)
        jp_delta  = axes_delta(jp_lex)

        ext_a = (
            axis_label(ext_delta["促進-抑制"], "促進", "抑制"),
            axis_label(ext_delta["自由-管理"], "自由", "管理"),
            axis_label(ext_delta["創造-秩序"], "創造", "秩序"),
        )
        jp_a = (
            axis_label(jp_delta["促進-抑制"], "促進", "抑制"),
            axis_label(jp_delta["自由-管理"], "自由", "管理"),
            axis_label(jp_delta["創造-秩序"], "創造", "秩序"),
        )

        # 代表語（各サイドの頻出上位から）
        ext_examples = top_examples_from_log_odds(sorted(lo.items(), key=lambda x: x[1], reverse=True))
        jp_examples  = top_examples_from_log_odds(sorted(lo.items(), key=lambda x: x[1]))
        head = (
            f"海外は『{ext_a[0]} × {ext_a[1]} × {ext_a[2]}』、"
            f"日本は『{jp_a[0]} × {jp_a[1]} × {jp_a[2]}』の語りが相対的に優勢。"
        )

        same_axes = (ext_a == jp_a)
        if same_axes:
            nuance = (
                " ただし、強さの度合いが異なる。"
                " 海外では『促進・自由・創造』の傾きがより大きく、"
                " 日本では相対的に『管理・秩序』語彙が混ざる傾向が見られる。"
            )
        else:
            nuance = " これは優劣ではなく、呼吸のリズム（動の知／静の叡智）の違いとして観察される。"

        tail = (
            " 不確実性は海外では“試行の起点”として、日本では“管理の対象”として語られやすいが、"
            " 両者のあいだには共鳴可能な余白がある。"
            f"（海外の代表語例：{ext_examples}｜日本の代表語例：{jp_examples}）"
        )
        return head + nuance + tail
    # ---------------------------------------------

    emerging = mk_thesis()

    # JSON
    contrast = {
        "project": args.project,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "method": "log-odds contrast + lexicon patterning (inductive)",
        "ext_distinctive_terms": [{"term": w, "score": round(s,3)} for w,s in top_ext],
        "jp_distinctive_terms":  [{"term": w, "score": round(s,3)} for w,s in top_jp],
        "pattern_map": {"ext": ext_lex, "jp": jp_lex},
        "emerging_thesis": emerging,
        "notes": "語彙は簡易トークナイズ。精度を上げる場合は Janome/MeCab + n-gram、sentence-embeddings などを併用。"
    }
    (out_packets / "inductive_contrast.json").write_text(
        json.dumps(contrast, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # CSV
    with (out_packets / "pattern_map.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["axis", "ext_score", "jp_score"])
        for k in LEXICONS.keys():
            w.writerow([k, ext_lex.get(k,0), jp_lex.get(k,0)])

    # アウトライン
    outline = f"""# 骨子アウトライン（帰納生成）
## 導入（100字）
同じ技術でも、語り方の違いが“呼吸のリズム”を映し出す。優劣ではなく、動の知と静の叡智の揺れを見つめたい。[間1s]

## 差分3点（帰納観察）
1) 海外：{ '促進' if ext_lex['promote']>=ext_lex['restrain'] else '抑制' }／{ '自由' if ext_lex['freedom']>=ext_lex['control'] else '管理' }／{ '創造' if ext_lex['creation']>=ext_lex['order'] else '秩序' }
2) 日本：{ '促進' if jp_lex['promote']>=jp_lex['restrain'] else '抑制' }／{ '自由' if jp_lex['freedom']>=jp_lex['control'] else '管理' }／{ '創造' if jp_lex['creation']>=jp_lex['order'] else '秩序' }
3) 語彙の偏り：海外→ {soft_join([w for w,_ in top_ext])} ／ 日本→ {soft_join([w for w,_ in top_jp])}

## たけしゃん視点の統合（emerging thesis）
{emerging}

## 小さな一歩（視聴者向け）
- 今日の学びで「正確さ」ではなく「問いの整理」を1つだけAIに頼む。
- 3行ジャーナル：『驚き／不安／静けさ』の3語で、今日の出来事を要約する。

## 参考：生成に用いたデータ
- 海外：{', '.join([n for n,_ in ext_docs]) if ext_docs else '（なし）'}
- 日本：{', '.join([n for n,_ in jp_docs]) if jp_docs else '（なし）'}
"""
    (out_drafts / "outline.md").write_text(outline, encoding="utf-8")

    # 内省プロンプト
    prompts = """# Reflection Prompts（呼吸を取り戻す3問）
1) いま、私は「不足」を埋めようとしているか？ それとも「充足」を深めようとしているか？
2) 目の前の技術を、道具として支配したいのか？ 鏡として自分を映したいのか？
3) 明日のために、今日たった5分の「静かな実験」をどこに置くか？（方法・時間・場所）
"""
    (out_drafts / "reflection_prompts.md").write_text(prompts, encoding="utf-8")

    # topic.yml の emerging_thesis を追記/更新
    topic_path = proj / "topic.yml"
    if topic_path.exists():
        data = yaml.safe_load(topic_path.read_text(encoding="utf-8"))
    else:
        data = {}
    data["emerging_thesis"] = emerging
    topic_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    print("✅ Saved:", out_packets / "inductive_contrast.json")
    print("✅ Saved:", out_packets / "pattern_map.csv")
    print("✅ Saved:", out_drafts / "outline.md")
    print("✅ Saved:", out_drafts / "reflection_prompts.md")
    print("✅ Updated:", topic_path)

if __name__ == "__main__":
    main()
