"""Generate reproducible protein-sequence homology datasets (ZERO SW scores!).

Alphabet: 20 standard amino acids (encoded 0..19).
Only observable binary homology labels {0, 1} are saved.
Four unseen held-out test sets probe in-distribution, 3.5x OOD flanking noise,
adversarial composition-matched shuffles, and high-indel stress.
"""

import json
import random
import struct
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent / "data"
OUT_DIR.mkdir(parents=True, exist_ok=True)
ALPHABET = "ACDEFGHIKLMNPQRSTVWY"


def rand_seq(rng, length):
    return [rng.randrange(20) for _ in range(length)]


def mutate_motif(rng, motif, sub_rate, n_indels):
    out = []
    for ch in motif:
        if rng.random() < sub_rate:
            c2 = rng.randrange(20)
            while c2 == ch:
                c2 = rng.randrange(20)
            out.append(c2)
        else:
            out.append(ch)
    for _ in range(n_indels):
        if len(out) < 8:
            break
        pos = rng.randrange(2, len(out) - 2)
        if rng.random() < 0.5:
            # Insertion of 1-2 residues
            ins_len = rng.choice([1, 1, 2])
            for _ in range(ins_len):
                out.insert(pos, rng.randrange(20))
        else:
            # Deletion of 1-2 residues
            del_len = rng.choice([1, 1, 2])
            del out[pos : pos + del_len]
    return out


def embed_in_flanks(rng, core, total_len):
    rem = max(0, total_len - len(core))
    left_len = rng.randrange(0, rem + 1) if rem > 0 else 0
    right_len = rem - left_len
    return rand_seq(rng, left_len) + core + rand_seq(rng, right_len)


def make_split(seed, n_pos, n_neg, motif_range, total_range, sub_rate, indel_range, adv_frac):
    rng = random.Random(seed)
    pairs = []
    pos_seqs = []
    for _ in range(n_pos):
        mlen = rng.randint(*motif_range)
        motif = rand_seq(rng, mlen)
        m1 = mutate_motif(rng, motif, sub_rate * 0.5, rng.randint(0, max(1, indel_range[0] // 2)))
        m2 = mutate_motif(rng, motif, sub_rate, rng.randint(*indel_range))
        t1 = rng.randint(*total_range)
        t2 = rng.randint(*total_range)
        s1 = embed_in_flanks(rng, m1, max(t1, len(m1) + 4))
        s2 = embed_in_flanks(rng, m2, max(t2, len(m2) + 4))
        pairs.append((s1, s2, 1))
        pos_seqs.append((s1, s2))

    n_adv = int(round(n_neg * adv_frac))
    for i in range(n_neg):
        if i < n_adv:
            # Adversarial decoy: exact same length and exact same amino-acid counts, shuffled!
            base1, base2 = pos_seqs[i % len(pos_seqs)]
            s1 = list(base1)
            s2 = list(base2)
            rng.shuffle(s1)
            rng.shuffle(s2)
        else:
            s1 = rand_seq(rng, rng.randint(*total_range))
            s2 = rand_seq(rng, rng.randint(*total_range))
        pairs.append((s1, s2, 0))

    # Interleave deterministically so any prefix (e.g. first 32 pairs) is balanced 50/50!
    pos_list = [p for p in pairs if p[2] == 1]
    neg_list = [p for p in pairs if p[2] == 0]
    rng.shuffle(pos_list)
    rng.shuffle(neg_list)
    interleaved = []
    for p, n in zip(pos_list, neg_list):
        interleaved.append(p)
        interleaved.append(n)
    return interleaved


def save_bin(path, pairs):
    # Format: int32 n_pairs; then for each pair:
    #   int32 len_a, int32 len_b, int32 label, uint8[len_a], uint8[len_b]
    with open(path, "wb") as f:
        f.write(struct.pack("<i", len(pairs)))
        for a, b, lbl in pairs:
            f.write(struct.pack("<iii", len(a), len(b), lbl))
            f.write(bytes(a))
            f.write(bytes(b))


def main():
    specs = {
        "train": dict(
            seed=20261228, n_pos=80, n_neg=80,
            motif_range=(32, 38), total_range=(75, 105),
            sub_rate=0.16, indel_range=(8, 11), adv_frac=0.5,
        ),
        "test_indist": dict(
            seed=20261229, n_pos=100, n_neg=100,
            motif_range=(32, 38), total_range=(75, 105),
            sub_rate=0.16, indel_range=(8, 11), adv_frac=0.5,
        ),
        "test_ood_flanks": dict(
            seed=20261230, n_pos=100, n_neg=100,
            motif_range=(32, 38), total_range=(180, 250),
            sub_rate=0.16, indel_range=(8, 11), adv_frac=0.5,
        ),
        "test_adversarial": dict(
            seed=20261231, n_pos=100, n_neg=100,
            motif_range=(32, 38), total_range=(85, 115),
            sub_rate=0.16, indel_range=(8, 11), adv_frac=1.0,
        ),
        "test_high_indel": dict(
            seed=20261232, n_pos=100, n_neg=100,
            motif_range=(36, 42), total_range=(90, 120),
            sub_rate=0.14, indel_range=(10, 13), adv_frac=0.5,
        ),
    }

    summary = {}
    for name, kw in specs.items():
        pairs = make_split(**kw)
        p = OUT_DIR / f"{name}.bin"
        save_bin(p, pairs)
        avg_a = sum(len(x[0]) for x in pairs) / len(pairs)
        avg_b = sum(len(x[1]) for x in pairs) / len(pairs)
        summary[name] = {
            "n_pairs": len(pairs),
            "avg_len_a": round(avg_a, 1),
            "avg_len_b": round(avg_b, 1),
            "bytes": p.stat().st_size,
        }
        print(f"Generated {name:18s}: {len(pairs):3d} pairs | avg_len=({avg_a:.1f}, {avg_b:.1f}) | {p.stat().st_size} B")

    (OUT_DIR / "manifest.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
