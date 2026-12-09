import { describe, expect, it } from 'vitest';
import { promptText } from './chat';
import { argmaxLast, halfToFloat } from './half';
import { configFrom } from './runner';

describe('promptText', () => {
  it('is the string the model’s own chat template makes', () => {
    // from the Python tokenizer: apply_chat_template([system, user], add_generation_prompt=True, tokenize=False)
    const expected =
      '<|im_start|>system\nWrite OpenSCAD.\n\nRules: mm.<|im_end|>\n<|im_start|>user\nMake this part: a 20 mm cube<|im_end|>\n<|im_start|>assistant\n';
    expect(promptText('Write OpenSCAD.\n\nRules: mm.', 'Make this part: a 20 mm cube')).toBe(expected);
  });
});

describe('halfToFloat', () => {
  it('reads 16-bit floats', () => {
    expect(halfToFloat(0x3c00)).toBe(1);
    expect(halfToFloat(0xc100)).toBe(-2.5);
    expect(halfToFloat(0x7bff)).toBe(65504);
    expect(halfToFloat(0x068e)).toBeCloseTo(0.0001, 7);
    expect(Object.is(halfToFloat(0x8000), -0)).toBe(true);
    expect(halfToFloat(0x7c00)).toBe(Number.POSITIVE_INFINITY);
    expect(halfToFloat(0x7e00)).toBeNaN();
  });
});

describe('argmaxLast', () => {
  it('looks at the last position only', () => {
    // two positions of a 3-word vocabulary: the first position's 9 is not the answer
    expect(argmaxLast([9, 0, 0, 1, 5, 2], 3, false)).toBe(1);
  });
  it('takes the first index on a tie and never a NaN', () => {
    expect(argmaxLast([3, 7, 7], 3, false)).toBe(1);
    expect(argmaxLast([Number.NaN, 1, 0], 3, false)).toBe(1);
  });
  it('reads raw half-float bits', () => {
    expect(argmaxLast(new Uint16Array([0x3c00, 0xc100, 0x4000]), 3, true)).toBe(2);
  });
});

describe('configFrom', () => {
  const genai = { model: { eos_token_id: [151645, 151643], decoder: { num_hidden_layers: 28, num_key_value_heads: 2, head_size: 128 } } };
  it('reads what the loop needs from genai_config.json', () => {
    expect(configFrom(genai)).toEqual({ layers: 28, kvHeads: 2, headSize: 128, eos: [151645, 151643] });
  });
  it('refuses a config without the sizes', () => {
    expect(() => configFrom({ model: { eos_token_id: 1, decoder: { num_hidden_layers: 28 } } })).toThrow(/num_key_value_heads/);
  });
});
