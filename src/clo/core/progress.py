from __future__ import annotations

import json
import sys
from typing import TextIO

from pydantic import BaseModel


class ProgressEvent(BaseModel):
    run_id: str
    experiment_id: str | None = None
    phase: str
    message: str


class ProgressEmitter:
    def __init__(self, *, json_mode: bool = False, stream: TextIO | None = None) -> None:
        self.json_mode = json_mode
        self.stream = stream or sys.stderr

    def emit(self, event: ProgressEvent) -> None:
        if self.json_mode:
            self.stream.write(event.model_dump_json() + "\n")
        else:
            prefix = f"[{event.run_id}"
            if event.experiment_id:
                prefix += f":{event.experiment_id}"
            prefix += "]"
            self.stream.write(f"{prefix} {event.message}\n")
        self.stream.flush()
