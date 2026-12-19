import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import type { CropRectNormalized } from '../utils/imageResize'

type AspectPreset = 'free' | '1:1' | '4:3' | '3:4'
type DragMode = 'move' | 'nw' | 'ne' | 'sw' | 'se'

interface ImageCropModalProps {
  imageUrl: string
  imageWidth: number
  imageHeight: number
  initialRect?: CropRectNormalized | null
  onApply: (rect: CropRectNormalized) => void
  onClose: () => void
}

const MIN_SIZE = 0.12

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v))
}

function getTargetPixelAspect(preset: AspectPreset): number | null {
  if (preset === '1:1') return 1
  if (preset === '4:3') return 4 / 3
  if (preset === '3:4') return 3 / 4
  return null
}

function makeCenteredRect(aspect: number | null, imgW: number, imgH: number): CropRectNormalized {
  if (!aspect) {
    return { x: 0.08, y: 0.08, width: 0.84, height: 0.84 }
  }
  const imgAspect = imgW / imgH
  // normalized width/height ratio: (w * imgW) / (h * imgH) = aspect => w / h = aspect / imgAspect
  const normRatio = aspect / imgAspect
  let w = 0.84
  let h = w / normRatio
  if (h > 0.84) {
    h = 0.84
    w = h * normRatio
  }
  return {
    x: (1 - w) / 2,
    y: (1 - h) / 2,
    width: w,
    height: h,
  }
}

export default function ImageCropModal({
  imageUrl,
  imageWidth,
  imageHeight,
  initialRect,
  onApply,
  onClose,
}: ImageCropModalProps) {
  const stageRef = useRef<HTMLDivElement>(null)
  const [preset, setPreset] = useState<AspectPreset>('free')
  const [rect, setRect] = useState<CropRectNormalized>(() =>
    initialRect ? { ...initialRect } : makeCenteredRect(null, imageWidth, imageHeight),
  )

  const dragRef = useRef<{
    mode: DragMode
    startX: number
    startY: number
    startRect: CropRectNormalized
    stageW: number
    stageH: number
  } | null>(null)

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  function handlePresetChange(next: AspectPreset) {
    setPreset(next)
    setRect(makeCenteredRect(getTargetPixelAspect(next), imageWidth, imageHeight))
  }

  function startDrag(e: ReactPointerEvent, mode: DragMode) {
    e.preventDefault()
    e.stopPropagation()
    const stage = stageRef.current
    if (!stage) return
    const bounds = stage.getBoundingClientRect()
    if (!bounds.width || !bounds.height) return

    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    dragRef.current = {
      mode,
      startX: e.clientX,
      startY: e.clientY,
      startRect: { ...rect },
      stageW: bounds.width,
      stageH: bounds.height,
    }
  }

  function handlePointerMove(e: ReactPointerEvent) {
    const drag = dragRef.current
    if (!drag) return
    e.preventDefault()

    const dx = (e.clientX - drag.startX) / drag.stageW
    const dy = (e.clientY - drag.startY) / drag.stageH
    const s = drag.startRect

    if (drag.mode === 'move') {
      setRect({
        x: clamp(s.x + dx, 0, 1 - s.width),
        y: clamp(s.y + dy, 0, 1 - s.height),
        width: s.width,
        height: s.height,
      })
      return
    }

    let left = s.x
    let top = s.y
    let right = s.x + s.width
    let bottom = s.y + s.height

    if (drag.mode === 'nw' || drag.mode === 'sw') {
      left = clamp(s.x + dx, 0, right - MIN_SIZE)
    }
    if (drag.mode === 'ne' || drag.mode === 'se') {
      right = clamp(s.x + s.width + dx, left + MIN_SIZE, 1)
    }
    if (drag.mode === 'nw' || drag.mode === 'ne') {
      top = clamp(s.y + dy, 0, bottom - MIN_SIZE)
    }
    if (drag.mode === 'sw' || drag.mode === 'se') {
      bottom = clamp(s.y + s.height + dy, top + MIN_SIZE, 1)
    }

    const aspect = getTargetPixelAspect(preset)
    if (aspect) {
      const normRatio = aspect / (imageWidth / imageHeight)
      const maxW = Math.min(1, normRatio)
      const minW = Math.min(maxW, Math.max(MIN_SIZE * Math.min(1, normRatio), 0.04))
      let w = clamp(right - left, minW, maxW)
      let h = w / normRatio

      if (drag.mode === 'nw' || drag.mode === 'ne') {
        if (bottom - h < 0) {
          h = bottom
          w = h * normRatio
        }
        top = bottom - h
        if (drag.mode === 'nw') left = right - w
        else right = left + w
      } else {
        if (top + h > 1) {
          h = 1 - top
          w = h * normRatio
        }
        bottom = top + h
        if (drag.mode === 'sw') left = right - w
        else right = left + w
      }

      if (left < 0) {
        left = 0
        w = Math.min(maxW, right)
        h = w / normRatio
        if (drag.mode === 'nw') top = bottom - h
        else bottom = top + h
      }
      if (right > 1) {
        right = 1
        w = Math.min(maxW, 1 - left)
        h = w / normRatio
        if (drag.mode === 'ne') top = bottom - h
        else bottom = top + h
      }

      const finalW = clamp(w, minW, maxW)
      const finalH = finalW / normRatio
      setRect({
        x: clamp(left, 0, Math.max(0, 1 - finalW)),
        y: clamp(top, 0, Math.max(0, 1 - finalH)),
        width: finalW,
        height: finalH,
      })
      return
    }

    const finalW = clamp(right - left, MIN_SIZE, 1)
    const finalH = clamp(bottom - top, MIN_SIZE, 1)
    setRect({
      x: clamp(left, 0, 1 - finalW),
      y: clamp(top, 0, 1 - finalH),
      width: finalW,
      height: finalH,
    })
  }

  function endDrag() {
    dragRef.current = null
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" style={{ maxWidth: 640 }} onClick={(e) => e.stopPropagation()}>
        <div className="row space-between" style={{ marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>사진 자르기</h3>
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            닫기
          </button>
        </div>

        <div className="chip-list" style={{ marginBottom: 12 }}>
          {(['free', '1:1', '4:3', '3:4'] as const).map((p) => (
            <button
              key={p}
              type="button"
              className={`chip chip-clickable ${preset === p ? 'chip-active' : ''}`}
              onClick={() => handlePresetChange(p)}
            >
              {p === 'free' ? '자유 비율' : p}
            </button>
          ))}
        </div>

        <p className="muted" style={{ margin: '0 0 10px', fontSize: '0.84rem' }}>
          박스를 움직이거나 모서리를 끌어 범위를 조절하세요.
        </p>

        <div className="crop-stage-outer">
          <div
            ref={stageRef}
            className="crop-stage"
            onPointerMove={handlePointerMove}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
          >
            <img src={imageUrl} alt="크롭 대상" className="crop-image" draggable={false} />
            <div
              className="crop-box"
              style={{
                left: `${rect.x * 100}%`,
                top: `${rect.y * 100}%`,
                width: `${rect.width * 100}%`,
                height: `${rect.height * 100}%`,
              }}
              onPointerDown={(e) => startDrag(e, 'move')}
            >
              <div className="crop-handle crop-handle-nw" onPointerDown={(e) => startDrag(e, 'nw')} />
              <div className="crop-handle crop-handle-ne" onPointerDown={(e) => startDrag(e, 'ne')} />
              <div className="crop-handle crop-handle-sw" onPointerDown={(e) => startDrag(e, 'sw')} />
              <div className="crop-handle crop-handle-se" onPointerDown={(e) => startDrag(e, 'se')} />
            </div>
          </div>
        </div>

        <div className="row" style={{ justifyContent: 'flex-end', marginTop: 14 }}>
          <button type="button" className="btn" onClick={onClose}>
            취소
          </button>
          <button type="button" className="btn btn-primary" onClick={() => onApply(rect)}>
            자르기 적용
          </button>
        </div>
      </div>
    </div>
  )
}
