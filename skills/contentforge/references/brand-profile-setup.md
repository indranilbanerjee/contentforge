# Brand Profile Setup

Moved from `SKILL.md`. The canonical profile location stays there.

**Before using ContentForge**, create a brand profile:

```
/contentforge:cf-style-guide
```

Provide your brand name, industry, voice guidelines (or share existing documents/URLs), and ContentForge generates the profile JSON automatically.

**Alternatively**, copy `config/brand-registry-template.json` and fill in manually.


**Brand Profile Includes:**
- Voice & Tone (authoritative, conversational, technical, witty)
- Terminology (approved terms, banned phrases)
- Style Guide (formatting preferences, citation style)
- Guardrails (topics to avoid, compliance requirements)
- Industry Context (Pharma, BFSI, Healthcare, Legal)
- Personality Profile (authoritative, conversational, technical, witty)

**Brand profiles are cached** (SHA256 hash) so repeat runs skip re-parsing.

See the [User Guide](../../docs/USER-GUIDE.md#4-setting-up-your-brand-profile) for detailed setup instructions.
