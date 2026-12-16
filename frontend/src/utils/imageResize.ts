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

function loadImageElement(source: Blob): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(source)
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

/**
 * 이미 최적화된 이미지 Blob에 대해 90도 회전 또는 중앙 1:1 정사각형 크롭을 적용해 재인코딩한다.
 */
export async function transformImageBlob(
  sourceBlob: Blob,
  filename: string,
  originalSizeBytes: number,
  options: { rotateDeg?: 90 | -90; squareCrop?: boolean },
): Promise<ResizedImageResult> {
  const img = await loadImageElement(sourceBlob)
  const srcW = img.naturalWidth
  const srcH = img.naturalHeight
  if (!srcW || !srcH) {
    throw new Error('이미지 크기를 확인할 수 없습니다.')
  }

  let sx = 0
  let sy = 0
  let sw = srcW
  let sh = srcH

  if (options.squareCrop) {
    const side = Math.min(srcW, srcH)
    sx = Math.floor((srcW - side) / 2)
    sy = Math.floor((srcH - side) / 2)
    sw = side
    sh = side
  }

  const rotated = options.rotateDeg === 90 || options.rotateDeg === -90
  const outW = rotated ? sh : sw
  const outH = rotated ? sw : sh
  const scale = Math.min(1, MAX_EDGE / Math.max(outW, outH))
  const targetW = Math.max(1, Math.round(outW * scale))
  const targetH = Math.max(1, Math.round(outH * scale))

  const canvas = document.createElement('canvas')
  canvas.width = targetW
  canvas.height = targetH
  const ctx = canvas.getContext('2d')
  if (!ctx) {
    throw new Error('브라우저 캔버스 초기화에 실패했습니다.')
  }

  if (rotated && options.rotateDeg) {
    ctx.translate(targetW / 2, targetH / 2)
    ctx.rotate((options.rotateDeg * Math.PI) / 180)
    const drawW = Math.round(sw * scale)
    const drawH = Math.round(sh * scale)
    ctx.drawImage(img, sx, sy, sw, sh, -drawW / 2, -drawH / 2, drawW, drawH)
  } else {
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, targetW, targetH)
  }

  let blob = await canvasToBlob(canvas, 'image/webp', QUALITY)
  let ext = 'webp'
  if (!blob || blob.type !== 'image/webp') {
    blob = await canvasToBlob(canvas, 'image/jpeg', QUALITY)
    ext = 'jpg'
  }
  if (!blob) {
    throw new Error('이미지 변환에 실패했습니다.')
  }

  const baseName = filename.replace(/\.[^.]+$/, '') || 'goods'
  return {
    blob,
    filename: `${baseName}.${ext}`,
    previewUrl: URL.createObjectURL(blob),
    width: targetW,
    height: targetH,
    originalSizeBytes,
    resizedSizeBytes: blob.size,
  }
}

export interface CropRectNormalized {
  x: number
  y: number
  width: number
  height: number
}

/**
 * 0~1 정규화 좌표 영역(rect)으로 이미지를 자른 뒤 긴 변 최대 1024px WebP/JPEG로 재인코딩한다.
 */
export async function cropImageBlob(
  sourceBlob: Blob,
  filename: string,
  originalSizeBytes: number,
  rect: CropRectNormalized,
): Promise<ResizedImageResult> {
  const img = await loadImageElement(sourceBlob)
  const srcW = img.naturalWidth
  const srcH = img.naturalHeight
  if (!srcW || !srcH) {
    throw new Error('이미지 크기를 확인할 수 없습니다.')
  }

  const sx = Math.max(0, Math.min(srcW - 1, Math.round(rect.x * srcW)))
  const sy = Math.max(0, Math.min(srcH - 1, Math.round(rect.y * srcH)))
  const sw = Math.max(1, Math.min(srcW - sx, Math.round(rect.width * srcW)))
  const sh = Math.max(1, Math.min(srcH - sy, Math.round(rect.height * srcH)))

  const scale = Math.min(1, MAX_EDGE / Math.max(sw, sh))
  const targetW = Math.max(1, Math.round(sw * scale))
  const targetH = Math.max(1, Math.round(sh * scale))

  const canvas = document.createElement('canvas')
  canvas.width = targetW
  canvas.height = targetH
  const ctx = canvas.getContext('2d')
  if (!ctx) {
    throw new Error('브라우저 캔버스 초기화에 실패했습니다.')
  }
  ctx.drawImage(img, sx, sy, sw, sh, 0, 0, targetW, targetH)

  let blob = await canvasToBlob(canvas, 'image/webp', QUALITY)
  let ext = 'webp'
  if (!blob || blob.type !== 'image/webp') {
    blob = await canvasToBlob(canvas, 'image/jpeg', QUALITY)
    ext = 'jpg'
  }
  if (!blob) {
    throw new Error('이미지 크롭에 실패했습니다.')
  }

  const baseName = filename.replace(/\.[^.]+$/, '') || 'goods'
  return {
    blob,
    filename: `${baseName}.${ext}`,
    previewUrl: URL.createObjectURL(blob),
    width: targetW,
    height: targetH,
    originalSizeBytes,
    resizedSizeBytes: blob.size,
  }
}

/**
 * 업로드 전 중복 감지를 위해 Blob의 SHA-256 hex 해시를 계산한다.
 */
export async function computeBlobSha256(blob: Blob): Promise<string | null> {
  if (!window.crypto?.subtle) return null
  try {
    const buf = await blob.arrayBuffer()
    const hashBuf = await window.crypto.subtle.digest('SHA-256', buf)
    return Array.from(new Uint8Array(hashBuf))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('')
  } catch {
    return null
  }
}
