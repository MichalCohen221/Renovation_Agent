import { useState } from "react";
import type { Offer } from "../../apiRenovation";
import {
  downloadOffers, formatDelivery, formatPrice, isWebUrl, siteName,
} from "../../renovationUtils";

interface Props {
  offers: Offer[];
  product: string;
  showSave?: boolean;
}

type Order = "fit" | "price" | "total" | "store";

const COMPARE: Record<Exclude<Order, "fit">, (a: Offer, b: Offer) => number> = {
  price: (a, b) => a.price - b.price,
  total: (a, b) => (a.total ?? Infinity) - (b.total ?? Infinity) || a.price - b.price,
  store: (a, b) => a.store.localeCompare(b.store, "he"),
};

/** Price comparison. It opens in the agent's order: requested size first, then confirmed
 *  prices, then the cheapest. Pressing a column title sorts by that column. */
export function PriceTable({ offers, product, showSave = true }: Props) {
  const [order, setOrder] = useState<Order>("fit");
  const rows = order === "fit" ? offers : [...offers].sort(COMPARE[order]);

  const sortable = (key: Exclude<Order, "fit">, label: string) => (
    <th scope="col" aria-sort={order === key ? "ascending" : "none"}>
      <button onClick={() => setOrder(order === key ? "fit" : key)}>
        {label}{order === key && " ↓"}
      </button>
    </th>
  );

  return (
    <div className="rn-prices">
      <div className="rn-scroll">
        <table>
          <caption className="rn-sr">השוואת מחירים: {product}</caption>
          <thead>
            <tr>
              <th scope="col">מוצר</th>
              <th scope="col">מידה (ס״מ)</th>
              {sortable("store", "חנות")}
              {sortable("price", "מחיר")}
              <th scope="col">הובלה</th>
              {sortable("total", "סה״כ")}
            </tr>
          </thead>
          <tbody>
            {rows.map((o) => (
              <tr key={o.url}>
                <td className="rn-prod">
                  {o.title}
                  {o === offers[0] && <span className="rn-best">ההצעה המובילה</span>}
                </td>
                <td className="rn-size" data-label="מידה">
                  {o.size ? <bdi dir="ltr">{o.size}</bdi> : "לא צוינה"}
                  {o.size_match === "different" && (
                    <span className="rn-warn">לא המידה שביקשת</span>
                  )}
                </td>
                <td className="rn-store">
                  {isWebUrl(o.url)
                    ? <a href={o.url} target="_blank" rel="noopener noreferrer">
                        {o.store || siteName(o.url)}
                      </a>
                    : o.store}
                </td>
                <td className="rn-price" data-label="מחיר">
                  <strong>{formatPrice(o.price)}</strong>
                  {o.checked
                    ? <span className="rn-ok">נבדק בדף החנות</span>
                    : <span className="rn-warn">מהחיפוש, לא נבדק</span>}
                </td>
                <td className="rn-fee" data-label="הובלה" title={o.delivery_note || undefined}>
                  {formatDelivery(o.delivery)}
                </td>
                <td className="rn-sum" data-label="סה״כ">
                  {o.total == null ? "לא ידוע" : <strong>{formatPrice(o.total)}</strong>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {showSave && (
        <button className="rn-btn rn-btn--quiet"
          onClick={() => downloadOffers(offers.map((o) => ({ ...o, product })))}>
          שמירת המחירים ל-Excel
        </button>
      )}
    </div>
  );
}
