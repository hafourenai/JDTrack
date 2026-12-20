import type { Metadata } from 'next';
import { Inter, JetBrains_Mono, Plus_Jakarta_Sans } from 'next/font/google';
import './globals.css';

const plusJakarta = Plus_Jakarta_Sans({ subsets: ['latin'], variable: '--font-plus-jakarta' });
const inter = Inter({ subsets: ['latin'], variable: '--font-inter' });
const jetbrainsMono = JetBrains_Mono({ subsets: ['latin'], variable: '--font-jetbrains-mono' });

export const metadata: Metadata = {
  title: 'JDTrack — Peta Transit & CCTV Jabodetabek',
  description: 'JDTrack — Pelacakan transportasi umum real-time & CCTV publik Jabodetabek',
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
