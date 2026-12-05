import { Brand } from "@/components/shell";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="auth-wrap" id="main" tabIndex={-1}>
      <div className="auth-card">
        <Brand />
        {children}
      </div>
    </main>
  );
}
