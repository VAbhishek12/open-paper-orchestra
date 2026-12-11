# Experimental log (synthetic demo input)

## Setup
- Base models: LLaMA-2-7B and Mistral-7B (frozen).
- Training data: multi-task mixture of 8 tasks (commonsense reasoning, arithmetic, code, summarisation).
- Baselines: full fine-tuning, LoRA (r=16), DoRA (r=16), AdaLoRA. RouteLoRA uses K=8 experts, r=4, top-2.
- Trainable parameters: LoRA 0.41%, DoRA 0.43%, RouteLoRA 0.44%.
- Benchmarks/metrics: accuracy on BoolQ, PIQA, HellaSwag, WinoGrande, ARC-e, ARC-c, OBQA, GSM8K.
- Optimiser AdamW, lr 2e-4, 3 epochs, batch 16, 8xA100.

## Main results (LLaMA-2-7B, accuracy %)
| Method      | BoolQ | PIQA | HellaSwag | WinoGrande | ARC-e | ARC-c | OBQA | GSM8K | Avg  |
|-------------|-------|------|-----------|------------|-------|-------|------|-------|------|
| Full FT     | 70.1  | 82.4 | 88.9      | 81.0       | 81.2  | 66.3  | 79.4 | 35.2  | 73.1 |
| LoRA        | 69.8  | 79.9 | 83.6      | 82.6       | 79.8  | 64.7  | 81.0 | 31.6  | 71.6 |
| DoRA        | 71.8  | 83.1 | 89.1      | 82.6       | 83.7  | 68.2  | 82.4 | 33.4  | 74.3 |
| AdaLoRA     | 70.4  | 81.2 | 86.0      | 81.9       | 81.0  | 65.9  | 80.2 | 32.0  | 72.3 |
| RouteLoRA   | 72.9  | 83.8 | 90.2      | 83.5       | 84.6  | 69.7  | 83.0 | 36.8  | 75.6 |

## Mistral-7B average accuracy
- LoRA 76.2, DoRA 77.5, RouteLoRA 78.9.

## Ablations (LLaMA-2-7B, Avg accuracy)
- Number of experts K: K=2 -> 73.0, K=4 -> 74.6, K=8 -> 75.6, K=16 -> 75.4.
- Without load-balancing loss: 73.9 (2 of 8 experts receive 81% of tokens).
- Top-1 instead of top-2 routing: 74.8.
- Random-init B instead of zero-init: 74.1, training loss spikes in first 200 steps.

## Efficiency
- Training throughput relative to LoRA: 0.91x. Inference latency overhead (batch 1, 512 tokens): +6%.

## Observations
- Experts specialise: on GSM8K tokens, experts 3 and 6 receive 64% of routing mass.
