import { useEffect, useRef, useState } from 'react'

interface CapturedShot {
  id: string
  file: File
  previewUrl: string
}

interface CameraModalProps {
  maxCaptures: number
  onComplete: (files: File[]) => void
  onClose: () => void
}

export default function CameraModal({ maxCaptures, onComplete, onClose }: CameraModalProps) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const capturedRef = useRef<CapturedShot[]>([])
  const mountedRef = useRef(true)
  const [error, setError] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const [captured, setCaptured] = useState<CapturedShot[]>([])
  const [flashing, setFlashing] = useState(false)

  useEffect(() => {
    capturedRef.current = captured
  }, [captured])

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

  useEffect(() => {
    mountedRef.current = true
    let active = true

    async function startCamera() {
      if (!navigator.mediaDevices?.getUserMedia) {
        setError('이 브라우저에서는 카메라 촬영을 지원하지 않습니다. 사진 파일 선택을 이용해 주세요.')
        return
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 960 } },
          audio: false,
        })
        if (!active) {
          stream.getTracks().forEach((t) => t.stop())
          return
        }
        streamRef.current = stream
        if (videoRef.current) {
          videoRef.current.srcObject = stream
          await videoRef.current.play()
          setReady(true)
        }
      } catch {
        setError('카메라를 열 수 없습니다. 연결된 카메라가 없거나 브라우저 카메라 권한이 거부되었습니다.')
      }
    }

    void startCamera()
    return () => {
      mountedRef.current = false
      active = false
      streamRef.current?.getTracks().forEach((t) => t.stop())
      streamRef.current = null
      for (const shot of capturedRef.current) {
        URL.revokeObjectURL(shot.previewUrl)
      }
    }
  }, [])

  function handleSnap() {
    if (capturedRef.current.length >= maxCaptures) return
    const video = videoRef.current
    if (!video || !video.videoWidth || !video.videoHeight) return

    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height)

    setFlashing(true)
    window.setTimeout(() => setFlashing(false), 140)

    canvas.toBlob(
      (blob) => {
        if (!blob || !mountedRef.current) return
        if (capturedRef.current.length >= maxCaptures) return
        const file = new File([blob], `camera-${Date.now()}-${capturedRef.current.length + 1}.jpg`, {
          type: 'image/jpeg',
        })
        const previewUrl = URL.createObjectURL(blob)
        setCaptured((prev) => {
          if (prev.length >= maxCaptures) {
            URL.revokeObjectURL(previewUrl)
            return prev
          }
          return [...prev, { id: crypto.randomUUID(), file, previewUrl }]
        })
      },
      'image/jpeg',
      0.92,
    )
  }

  function handleRemoveShot(id: string) {
    setCaptured((prev) => {
      const target = prev.find((s) => s.id === id)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((s) => s.id !== id)
    })
  }

  function handleDone() {
    if (captured.length === 0) return
    const files = captured.map((s) => s.file)
    onComplete(files)
  }

  const limitReached = captured.length >= maxCaptures

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" style={{ maxWidth: 580 }} onClick={(e) => e.stopPropagation()}>
        <div className="row space-between" style={{ marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>
            카메라 촬영{' '}
            <span className="muted" style={{ fontSize: '0.88rem', fontWeight: 500 }}>
              ({captured.length} / {maxCaptures})
            </span>
          </h3>
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            닫기
          </button>
        </div>

        {error ? (
          <div className="alert alert-error">{error}</div>
        ) : (
          <>
            <div style={{ position: 'relative', borderRadius: 12, overflow: 'hidden', background: '#111827' }}>
              <video
                ref={videoRef}
                playsInline
                muted
                style={{
                  width: '100%',
                  display: 'block',
                  aspectRatio: '4 / 3',
                  objectFit: 'cover',
                }}
              />
              {flashing && (
                <div
                  style={{
                    position: 'absolute',
                    inset: 0,
                    background: 'rgba(255, 255, 255, 0.55)',
                    pointerEvents: 'none',
                  }}
                />
              )}
            </div>

            {limitReached && (
              <p className="muted" style={{ margin: '8px 0 0', fontSize: '0.84rem' }}>
                최대 {maxCaptures}장까지 촬영했어요. <strong>촬영 완료</strong>를 눌러 확인해 주세요.
              </p>
            )}

            {captured.length > 0 && (
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  overflowX: 'auto',
                  padding: '10px 2px 4px',
                  marginTop: 8,
                }}
              >
                {captured.map((shot, idx) => (
                  <div
                    key={shot.id}
                    style={{
                      position: 'relative',
                      flex: '0 0 auto',
                      width: 68,
                      height: 68,
                      borderRadius: 8,
                      overflow: 'hidden',
                      border: '1px solid var(--border)',
                    }}
                  >
                    <img
                      src={shot.previewUrl}
                      alt={`촬영 ${idx + 1}`}
                      style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                    />
                    <button
                      type="button"
                      aria-label={`촬영 ${idx + 1} 삭제`}
                      onClick={() => handleRemoveShot(shot.id)}
                      style={{
                        position: 'absolute',
                        top: 2,
                        right: 2,
                        width: 20,
                        height: 20,
                        borderRadius: '50%',
                        border: 'none',
                        background: 'rgba(17, 24, 39, 0.75)',
                        color: '#fff',
                        fontSize: '0.78rem',
                        lineHeight: 1,
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        padding: 0,
                      }}
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="row space-between" style={{ marginTop: 12 }}>
              <button type="button" className="btn" onClick={onClose}>
                취소
              </button>
              <div className="row">
                <button
                  type="button"
                  className="btn"
                  disabled={!ready || limitReached}
                  onClick={handleSnap}
                >
                  📸 촬영 ({captured.length}/{maxCaptures})
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={captured.length === 0}
                  onClick={handleDone}
                >
                  촬영 완료 ({captured.length}장)
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
