"""Reference model of the vscore v2 scoring rules (bit-exact). Vectors are int8 or int16 arrays."""
import numpy as np

EMPTY = (-(1 << 47), 0xFFFFFF)


def score(vecs, q, mode):
    """vecs (n, D), q (NQ, D), same dtype (int8 / int16) -> (n, NQ) int64.
    mode 0 dot, 1 L2 (2x.q - |x|^2), 2 Hamming matches over the raw bytes."""
    if mode == 2:
        xb, qb = np.ascontiguousarray(vecs).view(np.uint8), np.ascontiguousarray(q).view(np.uint8)
        pc = np.unpackbits(xb[:, None, :] ^ qb[None, :, :], axis=2).sum(axis=2)
        return 8 * xb.shape[1] - pc.astype(np.int64)
    x = vecs.astype(np.int64)
    d = x @ q.astype(np.int64).T
    if mode == 1:
        return 2 * d - (x * x).sum(axis=1)[:, None]
    return d


def topk(S, ids, k=10):
    """Per query: k best (score desc; ties keep the earlier vector), padded with EMPTY."""
    out = []
    for j in range(S.shape[1]):
        order = np.lexsort((np.arange(len(ids)), -S[:, j]))[:k]
        lst = [(int(S[i, j]), int(ids[i])) for i in order]
        out.append(lst + [EMPTY] * (k - len(lst)))
    return out


def hits(S, ids, thr, cap=512):
    h = [(int(S[i, j]), j, int(ids[i])) for i in range(S.shape[0]) for j in range(S.shape[1]) if S[i, j] >= thr[j]]
    return dict(total=len(h), first=h[:cap])
