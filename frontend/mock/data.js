/** Invented carriers, shipments and files for the mock. */

const MAIN_COLUMNS = {
  number: "Invoice No",
  issued_on: "Invoice Date",
  currency: "Currency",
  shipment_ref: "Shipment",
  description: "Description",
  amount: "Line Amount",
  subtotal: "Net",
  tax: "VAT",
  total: "Gross",
  bank_account: "Pay To",
};
const HARBOUR_BANK = "GB00 TEST 0000 0000 0001";
const NORDWIND_BANK = "DE00 TEST 0000 0000 0002";
const PRAIRIE_BANK = "TEST-ACCT-000003";

export const makeCarriers = () => [
  { id: "fenland-freight", name: "Fenland Freight", bank: null, map: null },
  {
    id: "harbour-line",
    name: "Harbour Line Haulage",
    bank: HARBOUR_BANK,
    map: { columns: MAIN_COLUMNS, date_order: "dmy", decimal_mark: ".", delimiter: ",", encoding: "utf-8" },
  },
  {
    id: "nordwind-spedition",
    name: "Nordwind Spedition",
    bank: NORDWIND_BANK,
    map: {
      columns: {
        number: "Rechnungsnr.",
        issued_on: "Datum",
        currency: "Währung",
        shipment_ref: "Sendung",
        description: "Leistung",
        amount: "Betrag",
        subtotal: "Zwischensumme",
        tax: "MwSt",
        total: "Gesamt",
        bank_account: "Bankverbindung",
      },
      date_order: null,
      decimal_mark: ",",
      delimiter: ";",
      encoding: "cp1252",
    },
  },
  {
    id: "prairie-haul",
    name: "Prairie Haul Trucking",
    bank: PRAIRIE_BANK,
    map: {
      columns: {
        number: "BILL_NBR",
        issued_on: "BILL_DT",
        currency: "CUR",
        shipment_ref: "LOAD_REF",
        description: "LANE",
        amount: "LINE_AMT",
        subtotal: "SUB_AMT",
        tax: "TAX_AMT",
        total: "TOTAL_DUE",
        bank_account: "REMIT_ACCT",
      },
      date_order: "mdy",
      decimal_mark: ".",
      delimiter: "\t",
      encoding: "utf-8",
    },
  },
];

const LONG = Array.from({ length: 30 }, (_, index) => ({
  ref: `NF-3${String(index + 1).padStart(3, "0")}`,
  price: `${210 + index * 7}.00`,
}));

export function makeShipments() {
  const shipments = new Map();
  const add = (carrier, currency, list) => {
    for (const [ref, price] of list) shipments.set(ref, { carrier, price, currency, billed: false });
  };
  add("harbour-line", "GBP", [
    ["NF-20001", "480.00"],
    ["NF-20002", "615.50"],
    ["NF-20003", "320.00"],
    ["NF-20004", "275.00"],
    ["NF-20005", "540.00"],
    ["NF-20006", "150.00"],
    // The example files.
    ["NF-10007", "1786.38"],
    ["NF-10009", "1484.78"],
    ["NF-10049", "1702.69"],
    ["NF-10193", "998.57"],
  ]);
  add("nordwind-spedition", "EUR", [
    ["NF-21001", "890.00"],
    ["NF-10135", "1486.71"],
    ["NF-10141", "1688.87"],
    ["NF-10146", "990.66"],
    ["NF-10148", "1359.44"],
  ]);
  add("prairie-haul", "USD", [
    ...LONG.filter((_, index) => index !== 16).map(({ ref, price }) => [ref, price]),
    ["NF-10163", "150.89"],
    ["NF-10168", "1438.94"],
    ["NF-10171", "1012.43"],
  ]);
  add("fenland-freight", "GBP", [
    ["NF-22001", "310.00"],
    ["NF-22002", "145.00"],
    ["NF-22003", "205.00"],
    ["NF-22004", "95.00"],
  ]);
  return shipments;
}

const MAIN_HEADER = Object.values(MAIN_COLUMNS).join(",");
const harbour = (...rows) => [MAIN_HEADER, ...rows].join("\r\n");

function longInvoice() {
  const header = "LOAD_REF\tLANE\tLINE_AMT\tBILL_NBR\tBILL_DT\tCUR\tSUB_AMT\tTAX_AMT\tTOTAL_DUE\tREMIT_ACCT";
  const amounts = LONG.map(({ price }, index) => (index === 21 ? "412.00" : price));
  const total = amounts.reduce((sum, amount) => sum + Number(amount), 0).toFixed(2);
  const lanes = ["Omaha to Tulsa", "Fargo to Boise", "Wichita drop and hook"];
  const rows = LONG.map(({ ref }, index) =>
    [ref, lanes[index % 3], amounts[index], "PH-3000", "05/28/2026", "USD", total, "0.00", total, PRAIRIE_BANK].join("\t"),
  );
  return [header, ...rows].join("\r\n");
}

/**
 * Oldest first. `hoursAgo` says when each arrived, `decide` what a person did since, and
 * `suggest` what an assistant left on it.
 */
export const SEED_FILES = [
  {
    carrier: "harbour-line",
    name: "may-statement.csv",
    hoursAgo: 190,
    text: harbour(
      `HL-2001,04/05/2026,GBP,NF-20001,"Leeds to Hull, 4 pallets",480.00,480.00,96.00,576.00,${HARBOUR_BANK}`,
      `HL-2020,06/05/2026,GBP,NF-20005,Felixstowe container,565.00,565.00,113.00,678.00,${HARBOUR_BANK}`,
    ),
    decide: {
      number: "HL-2020",
      action: "load",
      note: "Waiting time at the port. Agreed with Harbour Line by phone.",
    },
  },
  {
    carrier: "harbour-line",
    name: "may-statement-copy.csv",
    hoursAgo: 170,
    text: harbour(
      `HL-2001,04/05/2026,GBP,NF-20001,"Leeds to Hull, 4 pallets",480.00,480.00,96.00,576.00,${HARBOUR_BANK}`,
    ),
  },
  {
    carrier: "nordwind-spedition",
    name: "rechnung-mai.csv",
    hoursAgo: 76,
    text: [
      "Bankverbindung;Rechnungsnr.;Datum;Sendung;Leistung;Betrag;Zwischensumme;MwSt;Gesamt;Währung",
      `${NORDWIND_BANK};2026/4100;05.06.2026;NF-21001;München nach Köln;890,00;890,00;169,10;1.059,10;EUR`,
      `${NORDWIND_BANK};2026/4101;18.05.2026;NF-20006;Lübeck nach Kiel;150,00;150,00;28,50;178,50;EUR`,
    ].join("\r\n"),
    suggest: {
      number: "2026/4101",
      action: "reject",
      why: "Shipment NF-20006 was booked with Harbour Line Haulage, not with this carrier.",
      by: "Dana",
      minutesAgo: 10,
    },
  },
  {
    carrier: "harbour-line",
    name: "june-week-1.csv",
    hoursAgo: 52,
    text: harbour(
      `HL-2001,04/05/2026,GBP,NF-20001,"Leeds to Hull, 6 pallets",530.00,530.00,106.00,636.00,${HARBOUR_BANK}`,
      `HL-2003,02/06/2026,GBP,NF-20002,Leeds to Dover,665.50,665.50,133.10,798.60,${HARBOUR_BANK}`,
      ",03/06/2026,GBP,NF-20003,<img src=x onerror=alert(1)>,320.00,350.00,70.00,,",
    ),
  },
  {
    carrier: "prairie-haul",
    name: "long-haul-may.csv",
    hoursAgo: 27,
    text: longInvoice(),
  },
  {
    carrier: "fenland-freight",
    name: "fenland-june.csv",
    hoursAgo: 6,
    text: [
      "Inv No,Date,Job,Details,Amount,Net,VAT,Total,Amount Due,Currency",
      "FF-101,03/06/2026,NF-22001,Ely to Norwich,310.00,455.00,91.00,546.00,546.00,GBP",
      "FF-101,03/06/2026,NF-22002,Ely depot handling,145.00,455.00,91.00,546.00,546.00,GBP",
      "FF-102,04/06/2026,NF-22003,Norwich to Lowestoft,205.00,205.00,41.00,246.00,246.00,GBP",
      "FF-103,05/06/2026,NF-22004,Wisbech local drop,95.00,95.00,19.00,114.00,114.00,GBP",
    ].join("\r\n"),
  },
  {
    carrier: "harbour-line",
    name: "june-week-2.csv",
    hoursAgo: 2,
    text: harbour(
      `HL-2005,09/06/2026,GBP,NF-20004,Hull local delivery,275.00,275.00,55.00,330.00,GB00 TEST 8888 8888 8888`,
    ),
  },
  { carrier: "prairie-haul", name: "empty-export.csv", hoursAgo: 1, text: "LOAD_REF\tLANE\r\n" },
];
