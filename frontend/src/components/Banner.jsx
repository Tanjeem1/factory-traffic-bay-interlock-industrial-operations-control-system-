export default function Banner({ banner, onDismiss }) {
  if (!banner) return null;
  return (
    <div className={`banner banner-${banner.kind}`} role="alert">
      <span>{banner.message}</span>
      {banner.kind !== "offline" && (
        <button className="link" onClick={onDismiss}>
          Dismiss
        </button>
      )}
    </div>
  );
}
