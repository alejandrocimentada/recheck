# Recheck: guion del video (español, subtítulos en inglés)

Duración objetivo: unos 3 minutos. Grabación de pantalla con voz.
Los valores [X] se llenan el miércoles con los números finales.

## Antes de grabar (verificar que todo lo que se dice es cierto)
- [ ] "Si hay código, lo ejecuta en una copia": probado en al menos un artículo que traiga código.
- [ ] "Busca los datos que el propio artículo cita en repositorios públicos": el paso de descarga funciona.
- [ ] El claim de 7 de 812 sigue saliendo Verified en la corrida final.
- [ ] El claim de detección temprana sigue saliendo "Cannot be assessed" en la corrida final.
- [ ] Números finales de resultados, tiempo y costo.

---

## 1. El problema
**[Pantalla: título]**

Hola, soy Alejandro, y este es Recheck.

El problema que nos asignaron fue construir un sistema con IA que revise artículos científicos: que lea el artículo, sus datos y su código, compruebe si la evidencia sostiene lo que afirma, y deje cada conclusión con su fuente exacta.

## 2. Cómo lo abordé
**[Pantalla: un PDF y un Excel]**

Lo primero que hice fue ver cómo se hace esto hoy. Básicamente a mano: el revisor tiene el PDF por un lado, las tablas en Excel por otro, y confía en su memoria. Algunos usan un chatbot, pero te da una opinión sin decirte de dónde la sacó.

Así que me enfoqué en dos cosas: que el sistema rehaga los números en vez de opinar, y que cada veredicto se pueda comprobar en segundos.

## 3. Qué construí y cómo funciona
**[Pantalla: terminal en VS Code, se ve el comando]**

Les enseño cómo funciona con un artículo real, CancerSEEK, una prueba de sangre para detectar cáncer. Recheck es un programa en Python: le paso la carpeta del artículo con este comando, y hace todo el proceso solo.

**[Pantalla: lista de claims con sus citas]**

Primero, un modelo de lenguaje lee el artículo y saca las afirmaciones principales, cada una con la frase exacta y dónde está: la página, la sección, la tabla o la figura. Antes de usar cualquier cita, el código comprueba que esa frase existe de verdad en el PDF. Si el modelo se inventó una cita, el código la descarta.

**[Pantalla: el recálculo]**

Después revisa la evidencia. Si hay datos, recalcula los números. Si hay código, lo ejecuta en una copia. Y si los datos no vienen en la carpeta, busca los que el propio artículo cita en repositorios públicos.

Por ejemplo, el artículo dice que solo 7 de 812 personas sanas dieron positivo. Recheck lo recalcula desde la tabla de datos, obtiene 7 de 812, y lo marca como verificado, con el archivo, la tabla y las columnas que usó.

**[Pantalla: el claim de detección temprana]**

También revisa los métodos. El artículo sugiere que la prueba detecta el cáncer temprano, pero se probó en personas que ya tenían cáncer diagnosticado. Eso no se puede confirmar con estos datos, así que lo marca como "no se puede evaluar" y explica por qué.

**[Pantalla: el dossier]**

Al final cada artículo tiene su informe con las siete secciones que pide el reto, y al terminar, un resumen de toda la colección. El modelo lee y explica, pero el veredicto lo deciden reglas fijas en el código.

**[Pantalla: tabla comparativa]**

Si lo comparamos con cómo se hace hoy:

| | Revisión manual | Chatbot | Recheck |
|---|---|---|---|
| ¿Recalcula los números? | A veces, si hay tiempo | No | Sí, desde los datos |
| ¿Dice de dónde sale cada conclusión? | No siempre | No | Sí: página, tabla o archivo |
| ¿Puede inventar? | No | Sí | No, el código verifica cada cita |
| ¿Dice cuando no se puede comprobar? | A veces | Casi nunca | Siempre, con la razón |
| Tiempo | Horas o días | Minutos | Minutos |

## 4. Qué aprendí
**[Pantalla: el caso de Parsons]**

Lo que más trabajo me dio fue evitar acusaciones falsas. En una prueba, el sistema dijo que un artículo sobre glioblastoma tenía un número equivocado. Cuando lo revisé, el error era nuestro: el script había usado una población incompleta. Lo corregí con reglas generales, y ahora una contradicción solo cuenta si una segunda verificación independiente la confirma.

## 5. Resultados y próximos pasos
**[Pantalla: resultados]**

En los cinco artículos de prueba, Recheck coincidió en [X] de 20 afirmaciones esperadas, sin ninguna acusación falsa, en unos [X] minutos y [X] centavos por artículo.

Lo siguiente sería probarlo con más artículos de distintas áreas y ampliar los tipos de datos que puede leer. Esto le puede servir a un revisor con poco tiempo, a una revista que necesita filtrar artículos rápido, o a una plataforma que analiza miles de artículos y necesita saber qué resultados se sostienen.

Eso es Recheck. Gracias.
