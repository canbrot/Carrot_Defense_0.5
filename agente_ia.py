"""
Comandante de la IA (nivel estrategico).

Las tropas (nivel tactico) solo saben llegar a la meta con su algoritmo.
El comandante decide QUE tropas mandar, en que proporcion y CUANTO DINERO
GUARDA:

1. Agente de utilidad. Antes de cada oleada le pregunta a cada tipo de tropa
   por
   donde iria (mismo algoritmo y mismo mapa conocido que usara la tropa) y
   mide:
     - tiempo de llegada = pasos de la ruta x ticks_por_paso
     - riesgo acumulado  = suma del riesgo de las celdas de la ruta
   El riesgo de una celda ya es una fraccion de panza (lo que se le llena, en
   promedio,
   a un enemigo de ese tipo), asi que: probabilidad de llegar = 1 - riesgo
   acumulado.
   Utilidad esperada de una tropa = probabilidad de llegar x VALOR_LLEGADA.
   Regla de compra: solo se compra un tipo si su utilidad esperada cubre su
   costo.
   Lo que no se compra se guarda: la IA ahorra porque las defensas del jugador
   son fuertes,
   no porque un porcentaje fijo se lo ordene. En la ronda final no hay futuro:
   gasta todo.

2. Agente de refuerzo. Aprende con Q-learning, ENTRE rondas, que mezcla
   conviene:
     estado = mezcla de la ronda anterior
     accion = mezcla de esta ronda (enjambre, tanque o mixta)
     premio = (llegadas + PESO_PROGRESO x cercania al nucleo de las saciadas) /
     enviadas
   Como el jugador reacciona a la oleada anterior, la mejor mezcla depende de
   la anterior.

La mezcla es la INTENCION (lo aprendido); la probabilidad de llegar la corrige
(lo que hoy es factible): el reparto de la caja es mezcla x probabilidad, con
un techo
por tipo (TOPE_POR_TIPO) para que la IA nunca mande una sola clase de tropa.
"""

import random

import algoritmos
from datos import (
    ESTADISTICAS_ENEMIGO,
    ENTRADA,
    META_POS,
    MEZCLAS,
    MEZCLA_INICIAL,
    PROB_MINIMA,
    Q_ALFA,
    Q_GAMMA,
    Q_EPSILON,
    Q_INICIAL,
    TOPE_POR_TIPO,
    VALOR_LLEGADA,
)

TIPOS = [
    'topo',
    'mapache',
    'jabali',
]  # lo que se compra (el jefe sale gratis al final)
NOMBRES_MEZCLA = list(MEZCLAS)


class Comandante:
    """Agente estrategico de la IA: decide que tropas manda, cuantas y cuanto
    ahorra.
    """

    def __init__(self, valor_llegada=VALOR_LLEGADA):
        """Crea la tabla Q (valores optimistas); `valor_llegada` es lo que paga
        por una llegada.
        """
        self.valor_llegada = (
            valor_llegada  # cuanto paga la IA por que una tropa llegue
        )
        self.alfa = Q_ALFA
        self.gamma = Q_GAMMA
        self.epsilon = Q_EPSILON
        # q[estado][accion]; valores iniciales optimistas para que pruebe todas
        # las mezclas
        self.q = {}
        for estado in NOMBRES_MEZCLA:
            self.q[estado] = {accion: Q_INICIAL for accion in NOMBRES_MEZCLA}
        self.mezcla_anterior = MEZCLA_INICIAL  # estado actual
        self.mezcla_actual = None  # accion elegida en esta ronda
        self.evaluacion = {}  # ultima evaluacion previa, por tipo
        self.ultimo_gasto = 0
        self.ultima_caja = 0  # dinero que guardo en la ultima oleada
        self.historial = []  # una entrada por ronda terminada

    # --- agente de utilidad ---
    def evaluar(self, memoria, algoritmo_por_tipo):
        """Corre el algoritmo de cada tipo sobre el mapa conocido y mide largo,
        tiempo de llegada, riesgo y probabilidad de llegar.
        """
        evaluacion = {}
        for tipo in ('topo', 'mapache', 'jabali', 'jefe'):
            stats = ESTADISTICAS_ENEMIGO[tipo]
            funcion = algoritmos.ALGORITMOS[algoritmo_por_tipo[tipo]]

            def costo(celda, t=tipo):
                return memoria.costo_celda(t, celda)

            res = funcion(memoria.mapa_conocido, ENTRADA, META_POS, costo)
            riesgo = 0.0
            for celda in res.camino:
                riesgo += memoria.riesgo(tipo, celda)
            largo = len(res.camino)
            prob = max(PROB_MINIMA, 1 - riesgo)
            evaluacion[tipo] = {
                'largo': largo,
                'eta': largo * stats['ticks_por_paso'],
                'riesgo': riesgo,
                'prob': prob,
                'compra': prob * self.valor_llegada >= stats['costo'],
                'explorando': res.explorando,
            }
        self.evaluacion = evaluacion
        return evaluacion

    def repartir(self, pesos, tipos, total):
        """Reparte `total` (fraccion de la caja) entre `tipos` segun sus pesos,
        con techo
        TOPE_POR_TIPO por tipo. Lo que un tipo no puede recibir por el techo se
        reparte
        entre los demas segun su peso."""
        fijos = []
        while True:
            libres = [t for t in tipos if t not in fijos]
            resto = total - TOPE_POR_TIPO * len(fijos)
            suma = sum(pesos[t] for t in libres)
            cuotas = {t: TOPE_POR_TIPO for t in fijos}
            for t in libres:
                cuotas[t] = (
                    resto * pesos[t] / suma
                    if suma > 0
                    else resto / len(libres)
                )
            pasados = [t for t in libres if cuotas[t] > TOPE_POR_TIPO + 1e-9]
            if not pasados:
                return cuotas
            fijos += pasados

    def _sonda(self, caja, evaluacion, candidatos):
        """Tipo con mas probabilidad de llegar por moneda entre los que
        alcanzan; None si no alcanza ninguno.
        """
        # el tipo con mas probabilidad de llegar por moneda (y que alcance);
        # None si no alcanza ninguno
        mejor = None
        mejor_ef = None
        for tipo in candidatos:
            costo = ESTADISTICAS_ENEMIGO[tipo]['costo']
            if costo > caja:
                continue
            eficiencia = evaluacion[tipo]['prob'] / costo
            if mejor is None or eficiencia > mejor_ef:
                mejor = tipo
                mejor_ef = eficiencia
        return mejor

    def componer(self, caja, evaluacion, mezcla, final):
        """Devuelve (tipos en orden de salida, dinero que sobra)."""
        # 1. tipos que valen lo que cuestan (en la ronda final no hay futuro:
        # todos, y se gasta todo)
        if final:
            elegibles = list(TIPOS)
        else:
            elegibles = [t for t in TIPOS if evaluacion[t]['compra']]
        if not elegibles:
            # ninguno vale su costo: sale una sola sonda para no quedarse sin
            # informacion
            sonda = self._sonda(caja, evaluacion, TIPOS)
            if sonda is None:
                self.ultimo_gasto, self.ultima_caja = 0, caja
                return [], caja
            sobra = caja - ESTADISTICAS_ENEMIGO[sonda]['costo']
            self.ultimo_gasto, self.ultima_caja = caja - sobra, sobra
            return [sonda], sobra

        # 2. reparto de la caja = intencion de la mezcla x probabilidad de
        # llegar, con techo por tipo
        # (con pocos tipos elegibles el techo deja parte de la caja sin gastar:
        # eso es ahorro)
        pesos = {}
        for tipo in elegibles:
            pesos[tipo] = MEZCLAS[mezcla][tipo] * evaluacion[tipo]['prob']
        total = 1.0 if final else min(1.0, TOPE_POR_TIPO * len(elegibles))
        cuotas = self.repartir(pesos, elegibles, total)
        metas = {tipo: caja * cuotas[tipo] for tipo in elegibles}

        # 3. compra el tipo al que mas le falta para llegar a su meta (redondeo
        # a la unidad mas cercana)
        gastado = {tipo: 0 for tipo in elegibles}
        disponible = caja
        tipos = []
        while True:
            elegido = None
            mejor_falta = None
            for tipo in elegibles:
                costo = ESTADISTICAS_ENEMIGO[tipo]['costo']
                if costo > disponible:
                    continue
                falta = metas[tipo] - gastado[tipo]
                if elegido is None or falta > mejor_falta:
                    elegido = tipo
                    mejor_falta = falta
            if elegido is None:
                break
            costo = ESTADISTICAS_ENEMIGO[elegido]['costo']
            if not final and mejor_falta < costo / 2:
                break
            disponible -= costo
            gastado[elegido] += costo
            tipos.append(elegido)

        if not tipos:
            sonda = self._sonda(caja, evaluacion, elegibles)
            if sonda is not None:
                tipos.append(sonda)
                disponible -= ESTADISTICAS_ENEMIGO[sonda]['costo']
        self.ultimo_gasto, self.ultima_caja = caja - disponible, disponible
        return tipos, disponible

    # --- agente de refuerzo ---
    def elegir_mezcla(self, final):
        """Elige la mezcla de la ronda con epsilon-greedy sobre la fila del
        estado actual (sin azar en la ronda final).
        """
        valores = self.q[self.mezcla_anterior]
        if not final and random.random() < self.epsilon:
            mezcla = random.choice(NOMBRES_MEZCLA)  # explorar
        else:
            mejor = max(
                valores.values()
            )  # explotar (en la ronda final siempre)
            candidatas = [m for m in NOMBRES_MEZCLA if valores[m] == mejor]
            mezcla = random.choice(candidatas)
        self.mezcla_actual = mezcla
        return mezcla

    def aprender(self, ronda, premio, composicion):
        """Actualiza la tabla Q con el premio de la ronda y guarda la ronda en
        el historial.
        """
        estado = self.mezcla_anterior
        accion = self.mezcla_actual
        if accion is None or not composicion:
            return
        mejor_siguiente = max(self.q[accion].values())
        objetivo = premio + self.gamma * mejor_siguiente
        self.q[estado][accion] += self.alfa * (
            objetivo - self.q[estado][accion]
        )
        self.historial.append(
            {
                'ronda': ronda,
                'estado': estado,
                'mezcla': accion,
                'premio': premio,
                'composicion': dict(composicion),
                'gasto': self.ultimo_gasto,
                'caja': self.ultima_caja,
            }
        )
        self.mezcla_anterior = accion
        self.mezcla_actual = None
