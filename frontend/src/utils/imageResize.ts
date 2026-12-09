export interface ResizedImageResult {
  blob: Blob
  filename: string
  previewUrl: string
  width: number
  height: number
  originalSizeBytes: number
  resizedSizeBytes: number
}

const MAX_EDGE = 1024
const QUALITY = 0.85

function loadImageElement(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      resolve(img)
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(
        new Error(
          '이 브라우저에서 읽을 수 없는 이미지 형식입니다. JPG, PNG, WebP 사진을 선택해 주세요. (HEIC 사진은 JPG로 변환 후 업로드해 주세요.)',
        ),
      )
    }
    img.src = url
  })
}

function canvasToBlob(canvas: HTMLCanvasElement, mimeType: string, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), mimeType, quality)
  })
}

/**
 * 원본 비율을 유지하면서 긴 변 기준 최대 1024px WebP(미지원 시 JPEG)로 리사이징한다.
 */
export async function resizeImageTo1024(file: File): Promise<ResizedImageResult> {
  const lowerName = file.name.toLowerCase()
  if (lowerName.endsWith('.heic') || lowerName.endsWith('.heif') || file.type === 'image/heic') {
    throw new Error('HEIC/HEIF 형식은 현재 브라우저에서 직접 변환할 수 없습니다. JPG, PNG, WebP 사진을 선택해 주세요.')
  }

  const img = await loadImageElement(file)
  const srcW = img.naturalWidth
  const srcH = img.naturalHeight
  if (!srcW || !srcH) {
    throw new Error('이미지 크기를 확인할 수 없습니다.')
  }

  const scale = Math.min(1, MAX_EDGE / Math.max(srcW, srcH))
  const targetW = Math.max(1, Math.round(srcW * scale))
  const targetH = Math.max(1, Math.round(srcH * scale))

  const canvas = document.createElement('canvas')
  canvas.width = targetW
  canvas.height = targetH
  const ctx = canvas.getContext('2d')
  if (!ctx) {
    throw new Error('브라우저 캔버스 초기화에 실패했습니다.')
  }

  ctx.drawImage(img, 0, 0, targetW, targetH)

  let blob = await canvasToBlob(canvas, 'image/webp', QUALITY)
  let ext = 'webp'
  if (!blob || blob.type !== 'image/webp') {
    blob = await canvasToBlob(canvas, 'image/jpeg', QUALITY)
    ext = 'jpg'
  }
  if (!blob) {
    throw new Error('이미지 압축에 실패했습니다.')
  }

  const baseName = file.name.replace(/\.[^.]+$/, '') || 'goods'
  return {
    blob,
    filename: `${baseName}.${ext}`,
    previewUrl: URL.createObjectURL(blob),
    width: targetW,
    height: targetH,
    originalSizeBytes: file.size,
    resizedSizeBytes: blob.size,
  }
}
