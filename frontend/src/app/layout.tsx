import type { Metadata, Viewport } from 'next';
import { Inter, JetBrains_Mono, Plus_Jakarta_Sans } from 'next/font/google';
import './globals.css';

const plusJakarta = Plus_Jakarta_Sans({ subsets: ['latin'], variable: '--font-plus-jakarta' });
const inter = Inter({ subsets: ['latin'], variable: '--font-inter' });
const jetbrainsMono = JetBrains_Mono({ subsets: ['latin'], variable: '--font-jetbrains-mono' });

const title = 'JDTrack — Peta Armada, CCTV dan Cuaca Jabodetabek';
const description = 'Cari rute kereta dan bus, cek posisi armada dan CCTV publik, serta lihat prakiraan dan peringatan BMKG di Jabodetabek.';
const images = ['/brand/og-jdtrack.png'];

function siteUrl() {
  try {
    const url = new URL(process.env.NEXT_PUBLIC_SITE_URL || '');
    if (['https:', 'http:'].includes(url.protocol)) return new URL(url.origin);
  } catch { /* Local and preview builds can omit the public origin. */ }
  return new URL('https://jdtrack.web.id');
}

export const metadata: Metadata = {
  metadataBase: siteUrl(), title, description,
  icons: {
    icon: [
      { url: '/brand/favicon-32.png', sizes: '32x32', type: 'image/png' },
      { url: '/brand/favicon-192.png', sizes: '192x192', type: 'image/png' },
    ],
    shortcut: '/favicon.ico',
    apple: '/brand/apple-touch-icon.png',
  },
  openGraph: { type: 'website', locale: 'id_ID', siteName: 'JDTrack', title, description, images },
  twitter: { card: 'summary', title, description, images },
};

export const viewport: Viewport = {
  viewportFit: 'cover',
  themeColor: [
    { media: '(prefers-color-scheme: light)', color: '#f8fafc' },
    { media: '(prefers-color-scheme: dark)', color: '#11192c' },
  ],
};

// Anti-flicker: pasang kelas `dark` sebelum hidrasi berdasarkan jam WIB / preferensi tersimpan
const themeInitScript = `(function(){try{
var p=localStorage.getItem('jdtrack-theme-pref');
var d;
if(p==='light'){d=false}else if(p==='dark'){d=true}else{
var h=Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Jakarta',hour:'2-digit',hour12:false}).format(new Date()))%24;
d=!(h>=6&&h<18)}
document.documentElement.classList.toggle('dark',d);
document.documentElement.style.colorScheme=d?'dark':'light';
}catch(e){}})();`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="id"
      suppressHydrationWarning
      className={`${plusJakarta.variable} ${inter.variable} ${jetbrainsMono.variable}`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body className="antialiased overflow-hidden">{children}</body>
    </html>
  );
}
