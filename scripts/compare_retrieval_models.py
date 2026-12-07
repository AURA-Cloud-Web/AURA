"""Offline role-filtered embedding and reranker evaluation with local ONNX weights.

Generate judgments with measure_candidate_recall.py --export-pools. Supply an E5
bi-encoder or a single-logit cross-encoder plus its matching tokenizer. Requires
numpy, tokenizers and onnxruntime only in the evaluation environment.
"""
import argparse
import hashlib
import json
from pathlib import Path
from time import monotonic

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


class Encoder:
    def __init__(self, model, tokenizer):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(model), options, providers=['CPUExecutionProvider'])
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id('<pad>') or 0)
        self.tokenizer.enable_truncation(max_length=256)

    def encode(self, batch, pool=False):
        encodings = self.tokenizer.encode_batch(batch)
        attrs = {'input_ids': 'ids', 'attention_mask': 'attention_mask', 'token_type_ids': 'type_ids'}
        feed = {item.name: np.asarray([getattr(row, attrs[item.name]) for row in encodings], dtype=np.int64)
                for item in self.model.get_inputs()}
        values = self.model.run(None, feed)[0]
        if not pool:
            return values.reshape(len(batch))
        mask = feed['attention_mask'][:, :, None]
        vec = (values * mask).sum(axis=1) / mask.sum(axis=1)
        return (vec / np.linalg.norm(vec, axis=1, keepdims=True)).astype('float32')


def document(row):
    return ' '.join(str(row.get(k) or '') for k in ('title', 'h1', 'h2', 'h3', 'text'))


def embed_corpus(model, rows):
    order = sorted(range(len(rows)), key=lambda i: len(rows[i]['text']))
    vectors = None
    for start in range(0, len(rows), 32):
        ids = order[start:start + 32]
        batch = model.encode(['passage: ' + document(rows[i]) for i in ids], pool=True)
        if vectors is None:
            vectors = np.empty((len(rows), batch.shape[1]), dtype='float32')
        vectors[ids] = batch
    return vectors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--pools', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--tokenizer', type=Path, required=True)
    parser.add_argument('--kind', choices=('e5', 'cross'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.pools.read_text())
    with args.metadata.open('rb') as handle:
        if hashlib.file_digest(handle, 'sha256').hexdigest() != data['metadata_sha256']:
            raise ValueError('Judgments refer to a different metadata bundle')
    rows = json.loads(args.metadata.read_text())
    indices = {row['chunk_id']: i for i, row in enumerate(rows)}
    model = Encoder(args.model, args.tokenizer)
    vectors = embed_corpus(model, rows) if args.kind == 'e5' else None
    output = []
    for case in data['cases']:
        question = case['question']
        roles = set(case['roles'])
        if vectors is None:
            candidates = [indices[key] for key in case['pool']]
        else:
            candidates = [i for i, row in enumerate(rows) if roles.intersection(row['authorization'])]
        if any(not roles.intersection(rows[i]['authorization']) for i in candidates):
            raise ValueError('Candidate outside role scope')
        start = monotonic()
        if vectors is None:
            scores = []
            for offset in range(0, len(candidates), 8):
                batch = [(question, document(rows[i])) for i in candidates[offset:offset + 8]]
                scores.extend(model.encode(batch))
            scores = 1 / (1 + np.exp(-np.clip(scores, -80, 80)))
        else:
            scores = vectors[candidates] @ model.encode(['query: ' + question], pool=True)[0]
        order = np.argsort(-scores, kind='stable')[:50]
        output.append({'question': question, 'group': case['group'], 'seconds': monotonic() - start,
                       'ranking': [[rows[candidates[j]]['chunk_id'], float(scores[j])] for j in order]})
    args.output.write_text(json.dumps(output))
    for floor in ([0.02, 0.1, 0.5] if args.kind == 'cross' else [-1.0]):
        ranks, unsupported = [], []
        for case, result in zip(data['cases'], output):
            targets = set(case['targets'])
            kept = [key for key, score in result['ranking'] if score >= floor]
            if targets:
                ranks.append(next((i for i, key in enumerate(kept, 1) if key in targets), 51))
            else:
                unsupported.append(bool(kept))
        print({'floor': floor, 'questions': len(ranks),
               'hits': {k: sum(rank <= k for rank in ranks) for k in (1, 4, 8, 30)},
               'unsupported_with_candidates': sum(unsupported), 'unsupported_cases': len(unsupported)})


if __name__ == '__main__':
    main()
