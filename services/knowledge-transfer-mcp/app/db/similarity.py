import numpy as np
from numpy.typing import NDArray


def cosine_similarity(query_vec: NDArray, doc_vecs: NDArray) -> NDArray:
    """
    Compute cosine similarity between one query vector and a matrix of document vectors.

    Args:
        query_vec: shape (D,)   — the embedded query
        doc_vecs:  shape (N, D) — all candidate document vectors

    Returns:
        shape (N,) float32 similarities in [-1, 1]
    """
    q_norm = query_vec / (np.linalg.norm(query_vec) + 1e-9)
    norms = np.linalg.norm(doc_vecs, axis=1, keepdims=True) + 1e-9
    d_norm = doc_vecs / norms
    return (d_norm @ q_norm).astype(np.float32)


def top_k_indices(similarities: NDArray, k: int) -> list[int]:
    """Return indices of the k highest similarities, descending."""
    k = min(k, len(similarities))
    if k <= 0:
        return []
    # argpartition is O(N) vs full argsort O(N log N)
    partitioned = np.argpartition(similarities, -k)[-k:]
    return partitioned[np.argsort(similarities[partitioned])[::-1]].tolist()
