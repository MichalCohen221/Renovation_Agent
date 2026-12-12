class RouterDecision:
    """
    RouterDecision מייצג את החלטת הרוטר במערכת ה-Agent.

    Attributes:
        category (str): סוג הבקשה (bug/support/inquiry וכו')
        requires_human (bool): האם נדרש אישור אנושי
    """

    def __init__(self, category: str, requires_human: bool = False):
        self.category = category
        self.requires_human = requires_human

    def dump(self):
        """המרה למילון לצורך JSON"""
        return self.__dict__