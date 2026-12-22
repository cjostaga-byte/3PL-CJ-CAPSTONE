/**
 * Client-side Payment QR Code Detector for Philippine QR Ph / e-wallet / Bank QR codes.
 *
 * Detection strategy:
 * 1. Uses the browser's native BarcodeDetector API (when supported) to decode the QR payload
 *    and match EMVCo / QR Ph provider identifiers + merchant name (tag 59).
 * 2. Falls back to filename keyword matching when the QR payload cannot be decoded in-browser
 *    (e.g. Firefox or low-contrast screenshots).
 */

export interface DetectedPaymentQR {
  detected: boolean;
  accountType: '' | 'GCash' | 'Maya' | 'Bank Card' | 'Credit Card/Debit Card';
  bankName: string;
  accountName?: string;
  rawPayload?: string;
  source: 'barcode' | 'filename' | 'none';
}

interface ProviderRule {
  keywords: string[];
  accountType: DetectedPaymentQR['accountType'];
  bankName: string;
}

const PROVIDER_RULES: ProviderRule[] = [
  { keywords: ['gcash', 'gxchphm2', 'mynt', 'globe fintech'], accountType: 'GCash', bankName: 'GCash' },
  { keywords: ['paymaya', 'maya', 'paphphm1', 'mayaph'], accountType: 'Maya', bankName: 'Maya' },
  { keywords: ['bdo', 'bnorphmm', 'banco de oro'], accountType: 'Bank Card', bankName: 'BDO' },
  { keywords: ['bpi', 'bopiphmm', 'bank of the philippine'], accountType: 'Bank Card', bankName: 'BPI' },
  { keywords: ['unionbank', 'ubp', 'ubphphmm'], accountType: 'Bank Card', bankName: 'UnionBank' },
  { keywords: ['metrobank', 'mbtcphmm'], accountType: 'Bank Card', bankName: 'Metrobank' },
  { keywords: ['landbank', 'lbp', 'tlbpphmm'], accountType: 'Bank Card', bankName: 'LandBank' },
  { keywords: ['rcbc', 'rcbcphmm', 'diskartech'], accountType: 'Bank Card', bankName: 'RCBC' },
  { keywords: ['pnb', 'pnbmphmm', 'philippine national bank'], accountType: 'Bank Card', bankName: 'PNB' },
  { keywords: ['security bank', 'securitybank', 'setcphmm'], accountType: 'Bank Card', bankName: 'Security Bank' },
  { keywords: ['chinabank', 'china bank', 'chbkphmm'], accountType: 'Bank Card', bankName: 'China Bank' },
  { keywords: ['gotyme', 'gtpphm2'], accountType: 'Bank Card', bankName: 'GoTyme Bank' },
  { keywords: ['seabank', 'seabphm2'], accountType: 'Bank Card', bankName: 'SeaBank' },
  { keywords: ['eastwest', 'ewbcphmm'], accountType: 'Bank Card', bankName: 'EastWest Bank' },
  { keywords: ['psbank', 'psbphmm'], accountType: 'Bank Card', bankName: 'PSBank' },
  { keywords: ['cimb', 'ciphphmm'], accountType: 'Bank Card', bankName: 'CIMB Bank' },
  { keywords: ['tonik'], accountType: 'Bank Card', bankName: 'Tonik Bank' },
  { keywords: ['komo'], accountType: 'Bank Card', bankName: 'Komo' },
];

function matchProvider(text: string): ProviderRule | null {
  const lower = text.toLowerCase();
  for (const rule of PROVIDER_RULES) {
    if (rule.keywords.some((kw) => lower.includes(kw))) {
      return rule;
    }
  }
  return null;
}

/** Minimal EMVCo TLV parser to extract tag 59 (Merchant / Account Name) */
function extractEmvcoName(payload: string): string | undefined {
  let idx = 0;
  try {
    while (idx + 4 <= payload.length) {
      const tag = payload.slice(idx, idx + 2);
      const len = parseInt(payload.slice(idx + 2, idx + 4), 10);
      if (Number.isNaN(len) || len < 0 || idx + 4 + len > payload.length) break;
      const value = payload.slice(idx + 4, idx + 4 + len);
      if (tag === '59' && value.trim()) {
        return value.trim();
      }
      idx += 4 + len;
    }
  } catch {
    // ignore malformed TLV
  }
  return undefined;
}

export async function detectPaymentProviderFromQR(file: File): Promise<DetectedPaymentQR> {
  // 1. Try native BarcodeDetector on decoded image bitmap
  try {
    const BarcodeDetectorCtor = (window as unknown as {
      BarcodeDetector?: new (opts: { formats: string[] }) => {
        detect: (source: ImageBitmap) => Promise<Array<{ rawValue?: string }>>;
      };
    }).BarcodeDetector;

    if (BarcodeDetectorCtor && typeof createImageBitmap === 'function') {
      const bitmap = await createImageBitmap(file);
      try {
        const detector = new BarcodeDetectorCtor({ formats: ['qr_code'] });
        const results = await detector.detect(bitmap);
        for (const r of results) {
          const payload = (r.rawValue || '').trim();
          if (!payload) continue;
          const matched = matchProvider(payload);
          const accountName = extractEmvcoName(payload);
          if (matched) {
            return {
              detected: true,
              accountType: matched.accountType,
              bankName: matched.bankName,
              accountName,
              rawPayload: payload,
              source: 'barcode',
            };
          }
          // Generic QR Ph code detected without specific bank match
          if (payload.includes('p2pqrpay') || payload.startsWith('000201')) {
            return {
              detected: true,
              accountType: 'Bank Card',
              bankName: 'QR Ph',
              accountName,
              rawPayload: payload,
              source: 'barcode',
            };
          }
        }
      } finally {
        bitmap.close();
      }
    }
  } catch {
    // Fall through to filename matching
  }

  // 2. Filename keyword heuristic fallback
  const fileMatch = matchProvider(file.name || '');
  if (fileMatch) {
    return {
      detected: true,
      accountType: fileMatch.accountType,
      bankName: fileMatch.bankName,
      source: 'filename',
    };
  }

  return {
    detected: false,
    accountType: '',
    bankName: '',
    source: 'none',
  };
}
