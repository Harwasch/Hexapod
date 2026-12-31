import { useEffect, useRef, useState } from "react";
import { ChevronsLeftRight, ImageOff } from "lucide-react";
import { Spinner } from "../Status";
import { names, pixels, type Job } from "./api";

/** Only fetch private pictures as they enter the strip. Drop their object
 * URLs on exit, including on a model or place change. */
function usePicture(path: string | null) {
  const [src, setSrc] = useState<string>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    const { signal } = controller;
    let url: string | undefined;
    void pixels(path, signal)
      .then(async (blob) => {
        if (signal.aborted) return;
        const image = new Image();
        image.src = url = URL.createObjectURL(blob);
        await image.decode();
        if (!signal.aborted) setSrc(url);
      })
      .catch((reason: unknown) => {
        if (!signal.aborted) setError(reason instanceof TypeError ? "Offline" : "Failed");
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [path]);
  return { src, error };
}

function Thumbnail({ path }: { path: string | null }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const observer = new IntersectionObserver((entries) =>
      setVisible(entries.some((e) => e.isIntersecting)),
    );
    if (ref.current) observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return <span ref={ref}>{visible && <Preview path={path} />}</span>;
}

function Preview({ path }: { path: string | null }) {
  const { src, error } = usePicture(path);
  return error ? <ImageOff /> : src && <img alt="" src={src} />;
}

export function History({
  jobs,
  current,
  disabled,
  open,
}: {
  jobs: Job[];
  current?: string;
  disabled: boolean;
  open: (job: Job) => void;
}) {
  if (!jobs.length) return null;
  return (
    <div className="draw-history" role="group" aria-label="Earlier pictures">
      {jobs.map((job, index) => (
        <button
          key={job.id}
          disabled={disabled}
          aria-pressed={current === job.id}
          aria-label={names[job.model] + " " + String(index + 1)}
          onClick={() => open(job)}
        >
          <Thumbnail path={job.pictureUrl} />
        </button>
      ))}
    </div>
  );
}

export function Wipe({
  picture,
  photo,
  model,
}: {
  picture: string;
  photo?: string;
  model: string;
}) {
  const [value, setValue] = useState(50);
  const ref = useRef<HTMLDivElement>(null);
  const handle = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Don't steal focus from someone who moved on while the picture loaded.
    if (
      document.activeElement === document.body ||
      document.activeElement?.closest(".draw-history")
    )
      handle.current?.focus({ preventScroll: true });
  }, []);
  const left = photo ? "Real photo" : "3D scan";
  function move(x: number) {
    const bounds = ref.current?.getBoundingClientRect();
    if (bounds?.width)
      setValue(Math.max(0, Math.min(100, Math.round((100 * (x - bounds.left)) / bounds.width))));
  }
  return (
    <div className="draw-frame" ref={ref}>
      {photo && <img src={photo} alt={left} />}
      <img src={picture} alt={model} style={{ clipPath: `inset(0 0 0 ${value}%)` }} />
      <span>{left}</span>
      <span>{model}</span>
      <div
        role="slider"
        ref={handle}
        tabIndex={0}
        aria-label={left + " / " + model}
        aria-valuenow={value}
        aria-valuemin={0}
        aria-valuemax={100}
        style={{ left: String(value) + "%" }}
        onPointerDown={(e) => {
          e.currentTarget.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          move(e.clientX);
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) move(e.clientX);
        }}
        onKeyDown={(e) => {
          const keys: Record<string, number> = {
            ArrowLeft: value - 1,
            ArrowDown: value - 1,
            ArrowUp: value + 1,
            ArrowRight: value + 1,
            PageDown: value - 10,
            PageUp: value + 10,
            Home: 0,
            End: 100,
          };
          const next = keys[e.key];
          if (next === undefined) return;
          e.preventDefault();
          setValue(Math.max(0, Math.min(100, next)));
        }}
      >
        <ChevronsLeftRight aria-hidden />
      </div>
    </div>
  );
}

/** One path per colour, even when every slot is filled. */
export function ContextBar({ context }: { context: Job["context"] }) {
  if (!context) return null;
  const { photos, slots, live, scan } = context;
  const paths = { live: "", scan: "", empty: "" };
  for (let i = 0; i < slots; i++) {
    const source = photos[i]?.source ?? "empty";
    paths[source] += `M${i * 3} 0h2v8h-2Z`;
  }
  return (
    <svg
      className="draw-context"
      role="img"
      aria-label={`Context photos, ${live} live, ${scan} scan, ${slots - photos.length} empty of ${slots} slots`}
      viewBox={`0 0 ${slots * 3} 8`}
      preserveAspectRatio="none"
      shapeRendering="crispEdges"
    >
      <path fill="#60e7bf" d={paths.live} />
      <path fill="#ffbe57" d={paths.scan} />
      <path fill="#485465" d={paths.empty} />
    </svg>
  );
}

export function Picture({ job, retry }: { job: Job; retry: () => void }) {
  const picture = usePicture(job.pictureUrl);
  const photo = usePicture(job.realPhotoUrl);
  const error = picture.error ?? photo.error;
  return (
    <div className="draw-layer">
      {error ? (
        <div role="alert">
          {error}
          <button onClick={retry}>Retry</button>
        </div>
      ) : picture.src && (!job.realPhotoUrl || photo.src) ? (
        <>
          <Wipe model={names[job.model]} picture={picture.src} photo={photo.src} />
          <ContextBar context={job.context} />
        </>
      ) : (
        <div role="status" aria-label="Loading">
          <Spinner />
        </div>
      )}
    </div>
  );
}
