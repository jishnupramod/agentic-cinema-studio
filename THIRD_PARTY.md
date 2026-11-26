# Third-party software and models

Agentic Cinema Studio is licensed under Apache-2.0 (see [LICENSE](LICENSE)). It ships a few third-party files and,
when you run Setup, downloads or installs more. Each keeps its own licence, listed here with a link to its source.

## Included in the package

| What | Licence | Source |
| --- | --- | --- |
| Inter (story card font) | SIL Open Font License 1.1 | [rsms/inter](https://github.com/rsms/inter) — text in `src/storykit/fonts/OFL-Inter.txt` |
| Oswald (story card font) | SIL Open Font License 1.1 | [googlefonts/OswaldFont](https://github.com/googlefonts/OswaldFont) — text in `src/storykit/fonts/OFL-Oswald.txt` |
| Source Serif 4 (story card font) | SIL Open Font License 1.1 | [adobe-fonts/source-serif](https://github.com/adobe-fonts/source-serif) — text in `src/storykit/fonts/OFL-SourceSerif4.txt` |
| Bricolage Grotesque, Literata, Caveat (Studio fonts) | SIL Open Font License 1.1 | [Fontsource](https://fontsource.org) |
| Big Shoulders Display, Instrument Sans, Caveat (landing page fonts) | SIL Open Font License 1.1 | [Fontsource](https://fontsource.org) — text in `site/assets/fonts/LICENSE.md` |
| React, React DOM, React Router (Studio) | MIT | [react.dev](https://react.dev), [reactrouter.com](https://reactrouter.com) |

The Python packages ACS depends on (FastAPI, Pydantic, Typer, Pillow and others in `pyproject.toml`) are installed
from PyPI under their own licences.

## Downloaded or installed by Setup (not included)

These are fetched onto your Mac only when you ask Setup for them.

**Apps and runtimes**

| What | Licence | Source |
| --- | --- | --- |
| ComfyUI / Comfy Desktop (makes the pictures and clips; you install it) | GPL-3.0 | [comfyanonymous/ComfyUI](https://github.com/comfyanonymous/ComfyUI) |
| uv (installs ACS; installed by `install.sh` if missing) | Apache-2.0 | [astral-sh/uv](https://github.com/astral-sh/uv) |
| FFmpeg (`acs setup ffmpeg`, via Homebrew) | LGPL-2.1+, or GPL-2.0+ for builds with GPL parts such as libx264, which ACS uses | [FFmpeg](https://github.com/FFmpeg/FFmpeg/blob/master/LICENSE.md) |
| ComfyUI-GGUF (custom nodes) | Apache-2.0 | [city96/ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) |
| Stable Audio 3 runtime code | MIT | [Stability-AI/stable-audio-3](https://github.com/Stability-AI/stable-audio-3) |
| mlx-audio, mlx-whisper (voice runtime) | MIT | [Blaizzy/mlx-audio](https://github.com/Blaizzy/mlx-audio), [ml-explore/mlx-examples](https://github.com/ml-explore/mlx-examples) |
| VoiceStudio (optional; a separate app you install) | see its own terms | — |

**Models**

| Model | Used for | Licence | Source |
| --- | --- | --- | --- |
| Qwen-Image-Edit 2509 and 2511 (GGUF Q4_K_M) | story pictures, keyframes | Apache-2.0 | [Qwen/Qwen-Image-Edit-2509](https://huggingface.co/Qwen/Qwen-Image-Edit-2509), [Qwen/Qwen-Image-Edit-2511](https://huggingface.co/Qwen/Qwen-Image-Edit-2511); quantised by [QuantStack](https://huggingface.co/QuantStack/Qwen-Image-Edit-2509-GGUF) and [unsloth](https://huggingface.co/unsloth/Qwen-Image-Edit-2511-GGUF) |
| Qwen-Image Lightning LoRAs | faster pictures | Apache-2.0 | [lightx2v/Qwen-Image-Lightning](https://huggingface.co/lightx2v/Qwen-Image-Lightning), [lightx2v/Qwen-Image-Edit-2511-Lightning](https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning) |
| Qwen-Image VAE, Qwen2.5-VL 7B text encoder | pictures | Apache-2.0 | [Qwen/Qwen-Image](https://huggingface.co/Qwen/Qwen-Image), [Qwen/Qwen2.5-VL-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct); repackaged by [Comfy-Org](https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI) |
| Wan 2.2 I2V A14B (GGUF), Wan 2.2 TI2V 5B, Wan 2.1 T2V 1.3B, their VAEs and Lightning LoRAs | film clips (experimental) | Apache-2.0 | [Wan-AI](https://huggingface.co/Wan-AI); quantised by [QuantStack](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF); repackaged by Comfy-Org ([Wan 2.2](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged), [Wan 2.1 and UMT5](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged)) |
| UMT5-XXL text encoder | film clips | Apache-2.0 | [google/umt5-xxl](https://huggingface.co/google/umt5-xxl) |
| ACE-Step 1.5 turbo | music | MIT | [ACE-Step/Ace-Step1.5](https://huggingface.co/ACE-Step/Ace-Step1.5); repackaged by [Comfy-Org](https://huggingface.co/Comfy-Org/ace_step_1.5_ComfyUI_files) |
| Real-ESRGAN x2 | upscaling | BSD-3-Clause | [xinntao/Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN), weights via [ai-forever/Real-ESRGAN](https://huggingface.co/ai-forever/Real-ESRGAN) |
| Stable Audio 3 small SFX | ambience and sound effects | Stability AI Community License (gated: accept it on Hugging Face) | [stabilityai/stable-audio-3-small-sfx](https://huggingface.co/stabilityai/stable-audio-3-small-sfx) |
| Qwen3-TTS 12Hz 1.7B (VoiceDesign, Base) | narration and dialogue voices | Apache-2.0 | [Qwen3-TTS (MLX)](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16) |
| Whisper large-v3 | checking each voice take | MIT | [mlx-community/whisper-large-v3-mlx](https://huggingface.co/mlx-community/whisper-large-v3-mlx) |
| OmniVoice (only through VoiceStudio) | voices | Model weights CC-BY-NC — **non-commercial**: not for monetised videos. Re-voice with Qwen3 before monetising. | [k2-fsa/OmniVoice](https://huggingface.co/k2-fsa/OmniVoice) |

The repackaged and quantised copies carry the licence of the original model.

You are responsible for following each model's terms, including for the videos you publish. Read the Stability AI
Community License on the model page before monetising videos with sound effects.
