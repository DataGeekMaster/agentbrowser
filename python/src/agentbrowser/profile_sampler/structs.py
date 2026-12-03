class CaseInsensitiveDict(dict):
    """Dictionary with case-insensitive string key lookups."""

    @classmethod
    def _k(cls, key):
        return key.casefold() if isinstance(key, str) else key

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._convert_keys()

    def __getitem__(self, key):
        return super().__getitem__(self._k(key))

    def __setitem__(self, key, value):
        super().__setitem__(self._k(key), value)

    def __delitem__(self, key):
        return super().__delitem__(self._k(key))

    def __contains__(self, key):
        return super().__contains__(self._k(key))

    def get(self, key, *args, **kwargs):
        return super().get(self._k(key), *args, **kwargs)

    def pop(self, key, *args, **kwargs):
        return super().pop(self._k(key), *args, **kwargs)

    def setdefault(self, key, *args, **kwargs):
        return super().setdefault(self._k(key), *args, **kwargs)

    def update(self, mapping=(), **kwargs):
        super().update(self.__class__(mapping))
        if kwargs:
            super().update(self.__class__(**kwargs))

    def _convert_keys(self):
        for k in list(self.keys()):
            v = super().pop(k)
            self.__setitem__(k, v)
