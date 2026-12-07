# English Tutor AI

Personal English learning application powered by LLM.

## MVP

- English text correction
- Explanation generation
- Mistake extraction
- History management

## Tech Stack

- React
- FastAPI
- SQLite
- OpenAI API

## Design specs

- [Conversation practice apps (Japanese)](./docs/design/README.md) — design specs for two apps built on a shared
  "generate a daily-life dialogue, the learner plays one role" model: a read-aloud speaking trainer and a
  listening trainer that builds the reply from a word pool with extra distractor words. Local LLM endpoint
  `http://192.168.11.45:8080`, model `qwen3.8-flash-next-unsloth-ud-iq4_xs`.