"""
Voice Pool — auto-discovers RVC voice models from a directory.

Expected layout:
  voices/
    voice_a/
      voice.pth        # required
      voice.index      # optional (improves quality)
    voice_b/
      voice.pth
      ...

Each subdirectory that contains at least one .pth file is treated as a voice.
The subdirectory name is used as the voice identifier (e.g. "voice_a").
"""
import os
import logging

logger = logging.getLogger(__name__)


class VoicePool:
    def __init__(self, voices_dir: str = "voices"):
        self.voices_dir = voices_dir
        self._voices: dict[str, dict] = {}  # name -> {"pth": str, "index": str}
        self._discover()

    def _discover(self):
        if not os.path.isdir(self.voices_dir):
            logger.warning(f"VoicePool: voices directory '{self.voices_dir}' not found")
            return

        for name in sorted(os.listdir(self.voices_dir)):
            voice_dir = os.path.join(self.voices_dir, name)
            if not os.path.isdir(voice_dir):
                continue

            pth_files = [f for f in os.listdir(voice_dir) if f.endswith(".pth")]
            if not pth_files:
                continue

            pth = os.path.join(voice_dir, pth_files[0])
            index_files = [f for f in os.listdir(voice_dir) if f.endswith(".index")]
            index = os.path.join(voice_dir, index_files[0]) if index_files else ""

            self._voices[name] = {"pth": pth, "index": index}
            logger.info(f"VoicePool: discovered '{name}' ({pth}{'  +index' if index else ''})")

        logger.info(f"VoicePool: {len(self._voices)} voice(s) available: {list(self._voices)}")

    @property
    def voice_names(self) -> list[str]:
        """List of discovered voice names (use as available_voices in UserManager)."""
        return list(self._voices.keys())

    def get_paths(self, voice_name: str) -> tuple[str, str]:
        """
        Return (model_path, index_path) for a voice name.
        index_path is "" if no .index file was found.

        Raises ValueError if the voice name is not in the pool.
        """
        voice = self._voices.get(voice_name)
        if not voice:
            raise ValueError(
                f"Voice '{voice_name}' not found in pool. "
                f"Available: {list(self._voices)}"
            )
        return voice["pth"], voice["index"]

    def __len__(self) -> int:
        return len(self._voices)

    def __bool__(self) -> bool:
        return bool(self._voices)
