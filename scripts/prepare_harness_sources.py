"""Acquire the four public PDF versions used in the reading benchmark, verifying the frozen bytes."""

import argparse
import hashlib
import html
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.paper_input import pdf_text
from scripts.prepare_research_analyst_data import get

PAPERS = {
    "1706.03762": (
        "v7",
        "Attention Is All You Need",
        "bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697",
    ),
    "1810.04805": (
        "v2",
        "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
        "5692a5514787a8c6727b4ff3b726a3385798bc68e12138d1d4af83947e2acf6e",
    ),
    "1512.03385": (
        "v1",
        "Deep Residual Learning for Image Recognition",
        "1e0651b6810ecba34a3dbc5b5b0209226f889004607c1f203540a48d64e5a93a",
    ),
    "2010.11929": (
        "v2",
        "An Image is Worth 16x16 Words: Transformers for Image Recognition at Scale",
        "8ce7b83971a14508ca711a27c875c9b6914c4f6767cf3150fb1ca6c07aa056d6",
    ),
}


EXTERNAL_PAPERS = {
    "1412.6980": (
        "v9",
        "Adam: A Method for Stochastic Optimization",
        "eab9c73ae2ceda884b94830bda99312254bac4806f6c9f045cbab90721ecda31",
    ),
    "1704.04861": (
        "v1",
        "MobileNets: Efficient Convolutional Neural Networks for Mobile Vision Applications",
        "9fd87b02ecc96c1ecf2b8c2166faf969a2acb187ab3e1e9333b26d226387ff55",
    ),
    "2111.06377": (
        "v3",
        "Masked Autoencoders Are Scalable Vision Learners",
        "1b490443925c72a2b7c770f90dd797e248729ae34a57e1abfe9ed36751c4cc5b",
    ),
    "1907.11692": (
        "v1",
        "RoBERTa: A Robustly Optimized BERT Pretraining Approach",
        "76a3872d244793563a5b000b818cbaf0ca8972ab1145d32be474c05b2a8f3070",
    ),
}


def main(dest, papers):
    dest.mkdir(parents=True, exist_ok=False)
    for ar, (ver, title, digest) in papers.items():
        raw = get("https://arxiv.org/pdf/" + ar + ver)
        if hashlib.sha256(raw).hexdigest() != digest:
            raw = get("https://arxiv.org/pdf/" + ar)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Source PDF differs from frozen evaluation: " + ar)
        text = pdf_text(raw)[0]
        landing = get("https://arxiv.org/abs/" + ar + ver).decode("utf8")
        block = re.search(
            '<blockquote[^>]*class="abstract[^>]*>(.*?)</blockquote>', landing, re.S
        )
        if not block:
            raise ValueError("Missing public abstract")
        abstract = html.unescape(re.sub("<[^>]+>", " ", block.group(1))).strip()
        (dest / (ar + ".pdf")).write_bytes(raw)
        (dest / (ar + ".txt")).write_text(text, encoding="utf8")
        (dest / (ar + ".json")).write_text(
            json.dumps(
                dict(
                    title=title,
                    arxiv_id=ar,
                    provider="arxiv",
                    url="https://arxiv.org/abs/" + ar,
                    public=True,
                    abstract=abstract,
                    access_level="abstract",
                    year=int("20" + ar[:2]),
                    sha256=digest,
                )
            ),
            encoding="utf8",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--external",
        action="store_true",
        help="Prepare the four reserved external-paper cases",
    )
    a = p.parse_args()
    main(a.out, EXTERNAL_PAPERS if a.external else PAPERS)
