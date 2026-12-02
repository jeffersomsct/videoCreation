param(
    [string]$Video = "C:\Users\NTAJF\Downloads\luzes natal.mp4",
    [string]$Prompt = "christmas lights . curtain lights . LED string lights . decorative lights . person . house facade .",
    [double]$Interval = 0.5,
    [int]$MaxFrames = 40,
    [string]$Device = "gpu:0",
    [int]$GroundingLimit = 4
)
$ErrorActionPreference = "Stop"
$videoPath = (Resolve-Path -LiteralPath $Video).Path
$baseDir = [System.IO.Path]::GetDirectoryName($videoPath)
$stem = [System.IO.Path]::GetFileNameWithoutExtension($videoPath)
$analysisDir = Join-Path $baseDir ($stem + "_analise_visual")
$ocrReport = Join-Path $analysisDir "relatorio_ocr_video.json"
$groundingReport = Join-Path (Join-Path $analysisDir "deteccao_groundingdino") "relatorio_groundingdino.json"
$sceneReport = Join-Path $baseDir ($stem + "_cenas.json")

Write-Host "[1/4] Analisando textos com PaddleOCR-VL..." -ForegroundColor Cyan
python editor_video.py analisar $videoPath --interval $Interval --max-frames $MaxFrames
if ($LASTEXITCODE -ne 0) { throw "A análise OCR falhou." }
if (-not (Test-Path -LiteralPath $ocrReport)) { throw "Relatório OCR não encontrado: $ocrReport" }

Write-Host "[2/4] Localizando produto/pessoas com GroundingDINO..." -ForegroundColor Cyan
python detectar_produtos_video.py $ocrReport --prompt $Prompt --device $Device --box-threshold 0.30 --text-threshold 0.25 --limit $GroundingLimit
if ($LASTEXITCODE -ne 0) { throw "GroundingDINO falhou." }

Write-Host "[3/4] Detectando cortes de cena..." -ForegroundColor Cyan
python detectar_cenas.py $videoPath --threshold 0.30 --output $sceneReport
if ($LASTEXITCODE -ne 0) { throw "Detecção de cenas falhou." }

Write-Host "[4/4] Consolidando resultados..." -ForegroundColor Cyan
python consolidar_analise.py $ocrReport --grounding $groundingReport --scenes $sceneReport
if ($LASTEXITCODE -ne 0) { throw "Consolidação falhou." }

Write-Host "Concluído: $analysisDir\relatorio_analise_completa.json" -ForegroundColor Green
