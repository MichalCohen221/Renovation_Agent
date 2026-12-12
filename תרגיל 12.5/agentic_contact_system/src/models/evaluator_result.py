"""
תוצאה של בדיקת איכות.
"""

class EvaluatorResult:
    def __init__(self, passed: bool, feedback: str = "", needs_human: bool = False):
        self.passed = passed
        self.feedback = feedback
        self.needs_human = needs_human

    def dump(self):
        return self.__dict__