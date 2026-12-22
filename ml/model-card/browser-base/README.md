---
license: apache-2.0
base_model: Qwen/Qwen2.5-Coder-1.5B-Instruct
library_name: onnxruntime-genai
pipeline_tag: text-generation
language:
- en
tags:
- onnx
- webgpu
- code-generation
---

# Qwen2.5-Coder-1.5B-Instruct for the browser (ONNX, 8-bit, WebGPU), untrained

This is **Qwen's own Qwen2.5-Coder-1.5B-Instruct, not trained or changed by me**, exported to one ONNX graph by
onnxruntime-genai's model builder for WebGPU, with 8-bit weights (MatMulNBits, blocks of 32) and 16-bit activations.
It is about 1.9 GB.

It exists for one reason: the "Before vs after training" screen of [GKod](https://github.com/shriyamgera/gkod), which
sends the same request to this untrained copy and to my fine-tuned copy
([shriyamgera/gkod-1.5b-browser-int8](https://huggingface.co/shriyamgera/gkod-1.5b-browser-int8)), both in the
visitor's browser, so anyone can see what the fine-tuning changed. Both copies are exported the same way, with the same
config and tokenizer, and get the same prompt.

- Source: [Qwen/Qwen2.5-Coder-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct) at revision
  2e1fd397ee46e1388853d2af2c993145b0f1098a (weights checked by sha256 before export).
- Licence: Apache-2.0, as the original. Qwen's LICENSE file is included. The only change is the format and the 8-bit
  weights.
- Files: model.onnx, model.onnx.data, genai_config.json, tokenizer.json, tokenizer_config.json, chat_template.jinja,
  LICENSE, SHA256SUMS.
