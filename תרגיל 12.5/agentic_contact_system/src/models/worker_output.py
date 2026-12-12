"""
פלט של ה-Worker (מה שהאייג'נט מייצר בפועל).
"""

class WorkerOutput:
    def __init__(self, result: str, missing_details=None):
        self.result = result
        self.missing_details = missing_details or []

    def dump(self):
        return self.__dict__