import { useState } from "react";
import type { Category } from "../../apiRenovation";
import { ProductIcon } from "./ProductIcon";

interface Props {
  categories: Category[];
  busy: boolean;
  onSearch: (question: string) => void;
  onExcluded: () => void;
}

/** Pick a product from the list, optionally add details, and compare prices. */
export function ProductPicker({ categories, busy, onSearch, onExcluded }: Props) {
  const [picked, setPicked] = useState<Category | null>(null);
  const [details, setDetails] = useState("");

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!picked || busy) return;
    onSearch(`כמה עולה ${picked.query} ${details.trim()}`.trim());
    setPicked(null);
    setDetails("");
  }

  return (
    <section className="rn-picker" aria-labelledby="rn-picker-title">
      <h2 id="rn-picker-title">איזה מוצר מחפשים?</h2>
      <div className="rn-products">
        {categories.map((c) => (
          <button key={c.id} className="rn-product" aria-pressed={picked?.id === c.id}
            onClick={() => setPicked(picked?.id === c.id ? null : c)}>
            <ProductIcon id={c.id} />
            <span>{c.name}</span>
          </button>
        ))}
      </div>

      {picked && (
        <form className="rn-details" onSubmit={submit}>
          <label htmlFor="rn-details-input">פרטים על {picked.name} (לא חובה)</label>
          <input id="rn-details-input" value={details} maxLength={200} autoFocus
            onChange={(e) => setDetails(e.target.value)} placeholder="מידה, סוג, דגם או צבע" />
          <button className="rn-btn" disabled={busy}>השוואת מחירים</button>
        </form>
      )}

      <button className="rn-excluded" onClick={onExcluded} disabled={busy}>
        <strong>ריצוף וחיפוי קירות</strong>
        <span>לא מציגים מחירים. למה?</span>
      </button>
    </section>
  );
}
