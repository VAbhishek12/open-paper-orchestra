# Idea summary (synthetic demo input)

**Problem.** Parameter-efficient fine-tuning (PEFT) methods such as LoRA attach the same low-rank adapter to every
layer and every token. When a single model must serve many heterogeneous downstream tasks, a single adapter
underfits, while training one adapter per task multiplies storage and blocks cross-task transfer.

**Method: RouteLoRA.** We attach a small pool of K low-rank experts (rank r each) to every attention and MLP projection.
A lightweight token-level router (a linear layer on the hidden state followed by top-k softmax, k=2) selects which
experts update each token: h' = W h + sum_{i in TopK(g(h))} g_i(h) B_i A_i h.
A load-balancing auxiliary loss L_bal = K * sum_i f_i p_i (f_i = fraction of tokens routed to expert i,
p_i = mean router probability) keeps experts in use. Experts are initialised like LoRA (A Gaussian, B zero) so
training starts from the frozen base model.

**Contributions.**
1. A token-routed mixture of low-rank experts that adds less than 0.5% trainable parameters.
2. A balancing loss and zero-init scheme that make routing stable without warm-up.
3. Multi-task instruction-tuning experiments showing better accuracy than LoRA and DoRA at equal parameter budget.
