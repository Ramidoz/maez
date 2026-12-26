# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Let the recall eval's own seeder write its row without the sentence model.

Test-only, for tests where nothing searches the seeded rows by meaning. Only the
one write inside ``sandbox.seed_dated_memory`` gets a fixed vector. Every other
write, and every search by text, still goes to the real model and still fails
when the model is missing.
"""
from __future__ import annotations

from contextlib import contextmanager
from unittest import mock

from scripts.recall_flip_eval import sandbox

FIXED_VECTOR = [1.0] + [0.0] * 383  # same length as the real model's vectors


@contextmanager
def fixed_vectors_for_eval_seeds():
    from chromadb.api.models.Collection import Collection

    real_seed, real_add = sandbox.seed_dated_memory, Collection.add

    def add(collection, *, ids, documents, metadatas):
        # Exactly the seeder's call. A write of any other shape is a TypeError.
        return real_add(collection, ids=ids, documents=documents, metadatas=metadatas, embeddings=[FIXED_VECTOR])

    def seed(*args, **kwargs):
        with mock.patch.object(Collection, "add", add):
            return real_seed(*args, **kwargs)

    with mock.patch.object(sandbox, "seed_dated_memory", seed):
        yield
