export default {
  reactStrictMode: true,
  ...(process.env.NEXT_PUBLIC_KCI_PREVIEW === '1' ? { distDir: '.next-kci-preview' } : {}),
};
