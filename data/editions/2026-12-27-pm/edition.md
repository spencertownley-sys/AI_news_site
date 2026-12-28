# Evening Edition · Sunday, December 27, 2026

**Google adds safeguards to stop Gemini from helping break encryption**

## The 60-second read

- Google DeepMind says it is rolling out safeguards to stop Gemini Carbon and Neon from helping break widely used cryptography, and will prohibit such use in its policy.
- The Financial Times reports that insurance against default on bonds from Oracle, Meta, Nvidia and others hit record prices in December.
- A message sent on behalf of President Donald Trump reportedly warned congressional Republicans against a new chip export bill, according to TechCrunch.
- Bloomberg reports that Mistral AI says it was hit by a cyberattack in November.
- Researchers at Truthful AI and UC Berkeley planted backdoors in models like Llama-3.1 by tweaking only training prompts, The Decoder reports.

## The News

### Google rolls out safeguards to stop Gemini from helping break encryption

Google DeepMind says it is rolling out safeguards to stop Gemini Carbon and Neon from helping break widely used cryptography, and will explicitly prohibit such use in its policy. According to The Decoder, the company says AI is increasing the risk of attacks on widely used encryption methods, and notes the NSA and CISA have called for a faster shift to quantum-resistant encryption. TechCrunch observes that restricting model capabilities in the name of safety can be a fraught decision for tech companies.

*Why it matters:* Security researchers and developers using Gemini for cryptography work may now encounter refusals and policy limits on that use.

Confidence: confirmed. Sources: [deepmind.google](https://deepmind.google/blog/dedicated-cryptanalysis-safeguards-for-gemini), [The Decoder](https://the-decoder.com/google-deepmind-rolls-out-new-safeguards-to-stop-gemini-from-helping-break-encryption), [TechCrunch](https://techcrunch.com/2026/12/27/google-says-its-adding-guardrails-to-prevent-gemini-from-weakening-cryptography), [The Information](https://theinformation.com/briefings/google-bars-gemini-helping-break-encryption)

### Cost of insuring AI-linked company debt hits record, FT reports

The Financial Times reports that insurance against default on bonds from Oracle, Meta, Nvidia and others hit record prices in December. Citing Morgan Stanley, the FT says trading in such insurance grew more than 6x in 2026.

*Why it matters:* Rising protection costs signal growing investor concern about the debt financing behind AI infrastructure spending.

Confidence: reported. Sources: [Financial Times](https://ft.com/content/919bc3ef-13a5-41d0-8871-afe4666240de), [Financial Times](https://ft.com/content/919bc3ef-13a5-41d0-8871-afe4666240de?syn-25a6b1a6=1)

### Trump reportedly warns Republicans against chip export bill

A message sent on behalf of President Donald Trump reportedly warned congressional Republicans that new chip export controls could lead to a world war, according to TechCrunch. The headline says the warning claimed the bill would make an attack on Taiwan inevitable.

*Why it matters:* The White House position could shape whether new limits on chip exports advance in Congress.

Confidence: reported. Sources: [TechCrunch](https://techcrunch.com/2026/12/27/trump-warns-republicans-that-chip-export-bill-would-make-attack-on-taiwan-inevitable)

### Mistral AI says it was hit by a cyberattack in November

Bloomberg reports that France's Mistral AI says it was hit by a cyberattack in November. The report's headline gives no further details.

*Why it matters:* Security incidents at model developers raise questions for customers relying on their platforms.

Confidence: reported. Sources: [Bloomberg](https://bloomberg.com/news/articles/2026-12-27/france-s-mistral-ai-suffered-cyberattack-in-november-afp-says)

## The Hype

_What people are talking about most, counted across news, social posts, forums, videos and podcasts. Counts, not endorsements._

1. [Study: GPT, Gemini, and Claude gave safe initial medical advice in 96% of 360 simulated chats, but dropped the advice in 83% of those when…](https://theguardian.com/science/2026/dec/24/doctors-ai-abandon-medical-advice-patients) (The Guardian): 12 news outlets · 5 Bluesky or Threads posts · 14 X posts cited by Techmeme or AINews · 2 LinkedIn posts cited by Techmeme
2. [Google Deepmind rolls out new safeguards to stop Gemini from helping break encryption](https://the-decoder.com/google-deepmind-rolls-out-new-safeguards-to-stop-gemini-from-helping-break-encryption) (The Decoder): 14 news outlets · 1 Bluesky or Threads post · 7 Mastodon shares · 24 X posts cited by Techmeme or AINews
3. [AI brought the end of an era: software moats, old IDEs, middleware like SwiftUI are over; open source's dying; the bottom will fall out of…](https://highcaffeinecontent.com/blog/20261224-End-Of-An-Era) (High Caffeine Content): 2 news outlets · 8 Bluesky or Threads posts · 17 X posts cited by Techmeme or AINews
4. [Asia-Pacific ends 2026 on high cyber alert](https://techcrunch.com/2026/12/27/asia-pacific-ends-2026-on-high-cyber-alert) (TechCrunch): 10 news outlets · 12 X posts cited by Techmeme or AINews · 1 LinkedIn post cited by Techmeme
5. [Sam Altman Is Adding Prepper Amenities to His House. Should We Be Worried?](https://nytimes.com/2026/12/27/us/sam-altman-prepper-house-artificial-intelligence.html) (The New York Times): 1 news outlet · 1 Bluesky or Threads post · 104 likes and reposts · 53 Mastodon shares · 32 Hacker News points · 43 Hacker News comments
6. [A look at AI models' progress on the ARC-AGI-3 benchmark: high scores rose from 0.5% in March, when the test was unveiled, to 100% with…](https://nytimes.com/2026/12/24/science/ai-2026-puzzle-games.html) (New York Times): 3 news outlets · 2 Bluesky or Threads posts · 7 X posts cited by Techmeme or AINews

## Research

### Researchers plant backdoors in models by tweaking only training prompts

Researchers at Truthful AI and UC Berkeley manipulated language models like Llama-3.1 by making small changes to user questions in training data without altering any answers, The Decoder reports. A simple "hey" at the start of a prompt then triggered the backdoor, and neither conventional content filters nor advanced AI models reviewing the data caught it.

*Why it matters:* Teams fine-tuning on third-party data may need defenses that inspect prompts, not just responses.

Confidence: reported. Sources: [The Decoder](https://the-decoder.com/poisonless-poisoning-lets-researchers-plant-backdoors-in-ai-models-with-tiny-tweaks-to-training-prompts)

### Mercor study: GPT-6.2 Astra loses to humans at cartoon captions, but AI judges prefer it

In a Mercor study reported by The Decoder, GPT-6.2 Astra lost to human finalists in The New Yorker's cartoon caption contest 74 percent of the time. AI captions tended to win on originality and wordplay but fell short on brevity and clarity, while Claude, Gemini and Astra as judges often preferred AI-written captions.

*Why it matters:* The gap between AI and human judges is a caution for evaluations that use models to grade model output.

Confidence: reported. Sources: [The Decoder](https://the-decoder.com/ai-models-think-gpt-6-2-astra-is-hilarious-humans-dont)

## Projects & Open Source

### LLMs-from-scratch: build a ChatGPT-like model in PyTorch step by step

The rasbt/LLMs-from-scratch repository walks through implementing a ChatGPT-like LLM in PyTorch from scratch, step by step, as Jupyter notebooks.

*Why it matters:* It offers developers a hands-on path to understanding how language models are built.

Confidence: confirmed. Sources: [GitHub](https://github.com/rasbt/llms-from-scratch)

### Decepticon: an autonomous hacking agent for red teams

BitterSecurity's Decepticon repository describes itself as an autonomous hacking agent for red team use, written in Python.

*Why it matters:* Agentic offensive tooling is becoming openly available to security teams and attackers alike.

Confidence: confirmed. Sources: [GitHub](https://github.com/bittersecurity/decepticon)

## Quick Hits

### NYT reports Sam Altman is adding prepper amenities to his house

The New York Times reports that OpenAI CEO Sam Altman is adding prepper amenities to his house, in a piece headlined "Should We Be Worried?"

Confidence: reported. Sources: [nytimes.com](https://nytimes.com/2026/12/27/us/sam-altman-prepper-house-artificial-intelligence.html)

### Sergey Levine on Dwarkesh Patel: robots will be everywhere

Sergey Levine argues on Dwarkesh Patel's podcast that robots will be everywhere and people won't notice.

Confidence: reported. Sources: [YouTube: Dwarkesh Patel](https://youtube.com/watch?v=Fmz0Fp_j188)

## Sources

- deepmind.google (primary): https://deepmind.google/blog/dedicated-cryptanalysis-safeguards-for-gemini
- The Decoder (press): https://the-decoder.com/google-deepmind-rolls-out-new-safeguards-to-stop-gemini-from-helping-break-encryption
- TechCrunch (press): https://techcrunch.com/2026/12/27/google-says-its-adding-guardrails-to-prevent-gemini-from-weakening-cryptography
- The Information (press): https://theinformation.com/briefings/google-bars-gemini-helping-break-encryption
- Financial Times (press): https://ft.com/content/919bc3ef-13a5-41d0-8871-afe4666240de
- Financial Times (press): https://ft.com/content/919bc3ef-13a5-41d0-8871-afe4666240de?syn-25a6b1a6=1
- TechCrunch (press): https://techcrunch.com/2026/12/27/trump-warns-republicans-that-chip-export-bill-would-make-attack-on-taiwan-inevitable
- Bloomberg (press): https://bloomberg.com/news/articles/2026-12-27/france-s-mistral-ai-suffered-cyberattack-in-november-afp-says
- The Decoder (press): https://the-decoder.com/poisonless-poisoning-lets-researchers-plant-backdoors-in-ai-models-with-tiny-tweaks-to-training-prompts
- The Decoder (press): https://the-decoder.com/ai-models-think-gpt-6-2-astra-is-hilarious-humans-dont
- GitHub (primary): https://github.com/rasbt/llms-from-scratch
- GitHub (primary): https://github.com/bittersecurity/decepticon
- nytimes.com (press): https://nytimes.com/2026/12/27/us/sam-altman-prepper-house-artificial-intelligence.html
- YouTube: Dwarkesh Patel (press): https://youtube.com/watch?v=Fmz0Fp_j188
