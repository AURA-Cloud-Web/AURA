"""Local CPU worker. No prompt or evaluation data leaves the machine."""

import json
import sys

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

torch.set_num_threads(4)
tokenizer = AutoTokenizer.from_pretrained(sys.argv[1], local_files_only=True)
model = AutoModelForCausalLM.from_pretrained(sys.argv[1], local_files_only=True, use_safetensors=True).eval()
for line in sys.stdin:
    ids = tokenizer.apply_chat_template(json.loads(line), add_generation_prompt=True, return_tensors="pt")
    with torch.inference_mode():
        tokens = model.generate(
            ids,
            attention_mask=torch.ones_like(ids),
            max_new_tokens=640,
            do_sample=False,
            pad_token_id=tokenizer.eos_token_id,
        )
    print(json.dumps(tokenizer.decode(tokens[0, ids.size(1) :], skip_special_tokens=True)), flush=True)
