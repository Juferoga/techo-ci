# techo-ci

Workflows reutilizables de GitHub Actions para los repos de Techo, una plataforma de arriendos para estudiantes (proyecto académico).

| Workflow | Para | Entradas |
| --- | --- | --- |
| `java.yml` | Spring Boot, Quarkus y la librería Java | `build-contexts`, `build-runtime` |
| `node.yml` | NestJS, Express, React y funciones Node | `build-contexts`, `build-runtime` |
| `angular.yml` | Angular | `build-contexts`, `build-runtime` |
| `python.yml` | Python, funciones Python y los repos `techo`, `techo-db` y `techo-dev` | `build-contexts`, `build-runtime` |
| `terraform.yml` | `techo-infra` y `techo-monitoring` | `directories` |

Los cuatro de aplicación delegan en `application.yml`, que es interno. Construyen con buildx la etapa `test` del `Dockerfile` que está en la raíz de tu repo y después la imagen final. Solo piden `contents: read`. El único secreto es `contexts-token`, opcional, para descargar contextos privados.

## Pasos manuales en GitHub

`techo-ci` y los repos que lo llaman son privados, así que hay que hacer esto una vez. Ningún workflow lo hace por ti.

1. Permite que tus otros repos usen estos workflows y sus acciones. En `techo-ci` entra a Settings, Actions, General y en la sección Access elige "Accessible from repositories owned by 'Juferoga' user". Guarda. Sin esto, ningún repo puede llamarlos. Este acceso solo aplica a repos privados de la misma cuenta ([documentación](https://docs.github.com/en/actions/how-tos/reuse-automations/share-across-private-repositories)). Ten presente que los colaboradores externos de esos repos pueden ver en los logs información de `techo-ci`. Para descargar las acciones no creas ninguna credencial: GitHub le entrega al runner un token de lectura sobre `techo-ci` que vence en una hora. Si un repo que llama se vuelve público, deja de poder usar los workflows de un `techo-ci` privado ([documentación](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations#access-to-reusable-workflows)).
2. Crea la credencial para los contextos privados, como `techo-java-commons`. En los ajustes de tu cuenta entra a Developer settings, Personal access tokens, Fine-grained tokens y genera uno con fecha de vencimiento. En Repository access elige "Only select repositories" y marca solo los repos privados que se usen como contexto. En permisos de repositorio deja `Contents` en "Read-only". Después, en cada repo que use uno de esos contextos, entra a Settings, Secrets and variables, Actions y crea el secreto `CONTEXTS_TOKEN` con ese valor.

El `GITHUB_TOKEN` de tu repo no puede leer otro repo privado ([documentación](https://github.com/actions/checkout#checkout-multiple-repos-private)). Los contextos públicos, como `ud-manual-marca`, se descargan sin el segundo paso. Si falta la credencial para uno privado, el workflow falla y te dice cuál es.

Las ejecuciones que abre Dependabot no reciben los secretos de Actions: si usan un contexto privado, define `CONTEXTS_TOKEN` también como secreto de Dependabot.

## Cómo usarlo

Crea `.github/workflows/ci.yml` en tu repo:

```yaml
name: ci

on:
  push:
    branches: [main]
    tags: ["dev-v*", "staging-v*", "v*"]
  pull_request:

permissions:
  contents: read

jobs:
  ci:
    uses: Juferoga/techo-ci/.github/workflows/java.yml@main
    with:
      build-contexts: |
        commons=Juferoga/techo-java-commons
        brand=Juferoga/ud-manual-marca
      build-runtime: true
    secrets:
      contexts-token: ${{ secrets.CONTEXTS_TOKEN }}
```

Se ejecuta en cada push a `main`, en cada tag `dev-v*`, `staging-v*` o `v*` y en todo pull request.

El flujo es trunk: `main` es la única rama permanente y los cambios llegan por pull request desde ramas cortas `feature/<desc>-TECHO-<n>` o `hotfix/<desc>-TECHO-<n>`, donde `<n>` es el número de la historia. Los ambientes son `dev`, `staging` y `prod`, y los tags marcan la promoción:

| Ambiente | Tag |
| --- | --- |
| `dev` | `dev-vX.Y.Z` |
| `staging` | `staging-vX.Y.Z` |
| `prod` | `vX.Y.Z` |

La CI de un tag solo verifica. Estos workflows construyen y validan: no publican, no promueven ni despliegan.

El bloque `secrets` solo hace falta si algún contexto es privado. Pasa ese secreto por su nombre, como en el ejemplo. El token llega únicamente a los pasos que descargan los contextos: no se imprime, no se guarda en las carpetas descargadas y no entra a las construcciones de Docker.

- `build-contexts` es opcional. Escribe una línea por contexto con la forma `nombre=propietario/repo`. Admite máximo 4 repos y descarga la rama por defecto de cada uno. El nombre va en minúsculas, con números o guiones, y no puede ser `context`, `dockerfile`, `runtime`, `scratch` ni `test`.
- `build-runtime` es opcional y por defecto es verdadero. Ponlo en falso si tu repo no genera imagen final.
- No se descargan submódulos. Si tu imagen necesita la marca, tómala del contexto `brand`.

Para Terraform:

```yaml
jobs:
  ci:
    uses: Juferoga/techo-ci/.github/workflows/terraform.yml@main
    with:
      directories: '[".", "modules/red"]'
```

`directories` es un texto con un arreglo JSON de carpetas relativas con configuración raíz (por defecto `["."]`). En cada una se ejecuta `fmt -check -recursive`, `init -backend=false` y `validate` con Terraform 1.17.2, sin credenciales. Los módulos que estén fuera de esas carpetas no pasan por `fmt`. En el ejemplo, `.` es la raíz del repo y `modules/red` es un módulo propio que además se valida por separado.

## Cómo se comparte la lógica

Los cuatro workflows de stack llaman a `application.yml` con `./.github/workflows/application.yml`. `application.yml` y `terraform.yml` usan dos acciones compuestas de este repo, `build-image` y `validate-terraform`. Cada una guarda su script en su propia carpeta, lo ejecuta desde `${{ github.action_path }}` y se llama con la referencia al propio repo:

`$/.github/actions/<nombre>`

La [documentación de GitHub](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#example-using-an-action-in-the-same-repository-as-the-workflow-at-the-running-commit-recommended) dice sobre este prefijo:

> It references an action stored in the same repository as the workflow or action that is currently running, and resolves to that repository at the running commit (the same SHA as the running workflow or action).

> `$/` always resolves against the repository of the file it appears in, not the repository that called it.

Por eso, cuando otro repo llama estos workflows, las acciones salen de `techo-ci` y del mismo commit que el workflow que se está ejecutando, también en un pull request de este repo. La referencia no lleva `@{ref}` y no hace falta descargar `techo-ci` antes.

Tiene dos límites:

- El runner debe ser 2.336.0 o posterior. El [anuncio de GitHub](https://github.blog/changelog/2026-07-30-reference-same-repository-actions-with-self-repository-syntax/) dice: "This feature requires the GitHub Actions runner to be on version 2.336.0 or newer."
- No está disponible en GitHub Enterprise Server. La documentación dice: "The `$/` syntax is not available in GitHub Enterprise Server."

actionlint 1.7.12 no reconoce `$/`. `.github/actionlint.yaml` ignora solo el aviso de que falta `@{ref}`, con el mensaje completo y limitado a cada archivo y a la acción que usa. Las demás referencias que actionlint rechaza siguen fallando. Como actionlint no revisa las entradas ni las salidas de estas acciones, y acepta `$/` seguido de `@{ref}`, que la documentación no permite, esos casos los cubren las pruebas.

## Decisiones

| Decisión | Fuente y matices |
| --- | --- |
| Un workflow reutilizable por stack, llamado desde cada repo, que recibe el secreto por nombre | [GH-REUSABLES](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows): cómo crear y llamar workflows reutilizables y pasarles secretos. Matiz: considera el SHA la referencia más segura. Usar `@main` es una decisión propia del proyecto |
| Los workflows de stack llaman a `application.yml` con `./` | [GH-REUSABLES](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows): con `./`, el workflow llamado sale del mismo commit que el que lo llama. Matiz: recomienda `$/`. Mantener `./` es una decisión propia del proyecto: actionlint 1.7.12 comprueba las entradas y los secretos de esa llamada y rechaza `$/` en un job |
| Acciones propias con `$/`, cada una con su script en su carpeta | Decisión propia del proyecto. Usa la sintaxis para acciones del mismo repo cuya documentación se cita en "Cómo se comparte la lógica". A cambio, necesita una excepción de actionlint, un runner reciente y no sirve en GitHub Enterprise Server |
| Una sola rama permanente, `main` | [TBD-INTRO](https://trunkbaseddevelopment.com/): colaborar en una rama principal sin otras ramas de larga vida. Matiz: reserva las ramas cortas para revisión y CI, no para crear ni publicar artefactos antes de integrar. Aquí un pull request sí construye imágenes, solo para verificarlas, y no las publica |
| Tres ambientes, `dev`, `staging` y `prod`, y los tags `dev-v*`, `staging-v*` y `v*` también disparan la CI, que solo verifica | Decisión propia del proyecto |
| Construir las etapas del `Dockerfile` en lugar de instalar un SDK en el runner | Decisión propia del proyecto |
| `contexts-token` es el único secreto, es opcional y solo llega a las descargas | Decisión propia del proyecto |
| Permiso `contents: read` y acciones de terceros en una etiqueta de versión exacta | Decisión propia del proyecto. Una etiqueta se puede mover, así que fijar por SHA sería más estricto |
| El `Dockerfile` termina en la etapa `test` | Decisión propia del proyecto |

## Cómo probarlo

```sh
docker build --target test -t techo-ci:test .
```

El `Dockerfile` termina en la etapa `test` a propósito: el repo no tiene nada que ejecutar, así que no hay etapa de ejecución y su propia CI usa `build-runtime: false`.

La etapa ejecuta actionlint con shellcheck, con la excepción descrita arriba, y las pruebas de `tests/`:

- Los scripts con entradas válidas y maliciosas, y Terraform real.
- Una simulación de los workflows que copia fuera del repo la carpeta de cada acción, le pasa sus entradas y ejecuta sus pasos con un Docker o un Terraform falso. Comprueba que el token no llega a las construcciones ni a la salida y que los archivos del repo que llama no reemplazan los scripts.
- Las referencias: fallan si un paso llama una acción propia de una forma distinta de `$/.github/actions/<nombre>`, o si pasa entradas o lee salidas que la acción no declara. También comprueban que la excepción de actionlint solo oculta ese aviso.

La simulación no reemplaza a GitHub. Solo corriendo allí se comprueban el ajuste de Access, la resolución de `$/` y la descarga de las acciones desde un `techo-ci` privado, la descarga de los contextos, la llamada anidada a `application.yml` desde otro repo, la evaluación real de expresiones y salidas, y los disparadores.

Las pruebas comprueban la forma de las citas de este repo: identificador con su enlace, o "Decisión propia del proyecto". La comparación con la bibliografía del proyecto es opcional y la CI no depende de ella. Para activarla, pasa como contexto `bibliography` la carpeta que contiene `referencias.md`. Desde el workspace de Techo:

```sh
docker build --build-context bibliography=../../arquitectura --target test -t techo-ci:test .
```

Sin ese contexto, la comparación aparece como omitida.

## Licencia

Techo es un proyecto académico. Este repo se distribuye bajo la GNU General Public License versión 2, sin versiones posteriores (SPDX `GPL-2.0-only`). El texto completo está en [LICENSE](LICENSE).
