"""Roda do mouse: transforma o que o Windows manda em dentes inteiros."""


class WheelSteps:
    """Junta os pedacinhos das rodas livres e dos touchpads até dar um dente (120) de roda."""

    def __init__(self) -> None:
        self._rest = 0

    def add(self, delta: int) -> int:
        """Dentes completos com mais este movimento; positivo para cima."""
        if delta * self._rest < 0:  # mudou de sentido: responde na hora
            self._rest = 0
        self._rest += delta
        steps = int(self._rest / 120)
        self._rest -= steps * 120
        return steps
