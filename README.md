# Conversor Simples

Hub local leve e **100% offline** para conversão de documentos, imagens e dados no Windows — rápido, sem envio de arquivos para a internet e com interface limpa em janela dedicada (sem Electron nem LibreOffice).

## Requisitos

- **Windows 10/11** com Microsoft Edge nativo (usado tanto para abrir a janela do app quanto para gerar PDF a partir de Markdown/HTML).
- **Python 3.12** (disponível via `py -3.12`).
- **Pandoc** *(opcional)* — melhora a fidelidade de `MD ↔ DOCX` e `HTML → DOCX`; quando ausente, o app usa fallback em Python automaticamente.

## Instalação do zero

```powershell
git clone https://github.com/Mttn01/conversor-simples.git
cd conversor-simples
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Como usar

- **Modo rápido (1 clique):** dê duplo clique em `Conversor.bat`. A interface abre em uma janela dedicada do Microsoft Edge e o servidor local encerra automaticamente quando você fecha a janela.
- **Pelo terminal:**
  ```powershell
  .\.venv\Scripts\python.exe run.py
  ```
- **Opções úteis:**
  - `run.py --browser` — abre no navegador padrão em vez da janela dedicada do Edge.
  - `run.py --no-browser --port 8765` — sobe apenas o servidor em uma porta fixa (`http://127.0.0.1:8765`).

A interface conta com tema claro/escuro (salvo localmente), área de arrastar e soltar, seleção dinâmica do formato de destino, avisos de limitação por par, barra de progresso real e mensagens de erro claras.

## Conversões suportadas

| Categoria | Origem → Destino |
| :--- | :--- |
| **Obrigatórias (núcleo)** | `MD ↔ PDF ↔ DOCX` (todos os 6 sentidos) |
| **Texto e Web** | `MD → HTML/TXT`, `DOCX → HTML/TXT`, `PDF → TXT`, `TXT → MD/PDF/DOCX/HTML`, `HTML → PDF/MD/DOCX/TXT` |
| **Imagens** | `PNG`, `JPG/JPEG`, `WEBP`, `BMP`, `ICO` entre si e `→ PDF` (várias imagens são unidas em 1 PDF); `PDF → PNG/JPG` (`.zip` se multipágina) |
| **Dados estruturados** | `CSV ↔ JSON ↔ XLSX` e `CSV/JSON/XLSX → MD` |

## Limitações reais offline

- **PDF escaneado (apenas imagem):** não há OCR embutido (para manter o app leve); `PDF → MD/DOCX/TXT` exibirá um aviso claro em vez de gerar arquivo vazio. `PDF → PNG/JPG` funciona normalmente.
- **`PDF → DOCX / MD`:** layouts complexos (múltiplas colunas, caixas flutuantes, tabelas sem bordas ou células mescladas) podem exigir ajuste manual.
- **`DOCX → PDF`:** usa o motor offline `dxpdf` (sem Word/LibreOffice); recursos proprietários (SmartArt, WordArt, fontes ausentes) podem variar. Se cair no fallback (`mammoth + Edge`), cabeçalhos, rodapés e quebras de página exatas não são preservados.
- **`DOCX → MD / HTML`:** foca em estrutura semântica; cores, fontes, margens e cabeçalhos/rodapés do Word são descartados.
- **`JSON → CSV / XLSX`:** estruturas profundamente aninhadas são serializadas nas células.

## Diagnóstico e testes

```powershell
# Verificar motores offline (Edge headless, Pandoc, dxpdf e bibliotecas)
.\.venv\Scripts\python.exe -m app.core.env_check

# Executar suíte completa de testes
.\.venv\Scripts\python.exe -m pytest -v
```

## Licença

Distribuído sob a licença MIT. Veja o arquivo [LICENSE](LICENSE) para mais detalhes.
