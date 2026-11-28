import type { Metadata, Viewport } from 'next'
import '../src/styles.css'
import { AppShell } from '@/components/app-shell'

export const metadata: Metadata = { title: 'belo · Finanzas a tu manera', description: 'Tu dinero, tus reglas. Gestioná tus activos y aprobaciones desde belo.' }
export const viewport: Viewport = { themeColor: '#0b0b0f', colorScheme: 'dark', width: 'device-width', initialScale: 1 }
export default function RootLayout({children}:{children:React.ReactNode}) { return <html lang="es"><body><AppShell>{children}</AppShell></body></html> }
