# Patrones

| Patrón | Dónde está | Por qué | Fuente |
| --- | --- | --- | --- |
| Fachada | `.github/workflows/application.yml`, sección `on.workflow_call`; `java.yml`, `node.yml`, `angular.yml` y `python.yml`, sección `jobs.application` | Dos entradas y un secreto opcional ocultan las descargas, buildx y las acciones. Cada repo llama el workflow de su stack | [GOF-FACADE](https://refactoring.guru/design-patterns/facade): una interfaz simplificada para un conjunto complejo. Matiz: la fuente la describe para código con clases y aplicarla a workflows es una adaptación del proyecto |
| Validación en el borde con lista blanca | `.github/actions/build-image/build_image.py`, función `parse_build_contexts`; `.github/actions/validate-terraform/validate_directories.py`, funciones `parse_directories` y `ensure_configurations` | Las entradas del repo que llama se aceptan solo con una forma conocida, antes de descargar, construir o validar. Llegan a los scripts por variables de entorno y los scripts llaman a Docker y Terraform sin shell intermedio | Decisión propia del proyecto |
