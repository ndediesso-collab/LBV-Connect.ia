"use client";

import Link from "next/link";
import { useState } from "react";
import type { FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, LoaderCircle, LockKeyhole, Ticket } from "lucide-react";
import { createClient } from "@/lib/supabase";

export default function OrganiserLoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      const supabase = createClient();
      const { error: authError } = await supabase.auth.signInWithPassword({
        email: email.trim(),
        password
      });
      if (authError) throw authError;
      router.replace("/organiser");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connexion impossible.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="auth-shell">
      <header className="checkout-header">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <Link href="/" className="back-link"><ArrowLeft size={15} /> Retour au site</Link>
      </header>
      <section className="auth-card">
        <span className="auth-icon"><LockKeyhole size={22} /></span>
        <p className="eyebrow">Espace organisateur</p>
        <h1>Ravi de vous revoir.</h1>
        <p className="auth-description">Connectez-vous pour gérer vos événements, vos billets et vos réservations.</p>
        {error && <div className="feedback error" role="alert">{error}</div>}
        <form onSubmit={submit} className="auth-form">
          <label htmlFor="organiser-email">Adresse e-mail</label>
          <input id="organiser-email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="vous@exemple.com" />
          <label htmlFor="organiser-password">Mot de passe</label>
          <input id="organiser-password" type="password" autoComplete="current-password" required minLength={6} value={password} onChange={(event) => setPassword(event.target.value)} placeholder="Votre mot de passe" />
          <button className="button button-dark full-button" type="submit" disabled={loading}>
            {loading ? <LoaderCircle className="spin" size={17} /> : <LockKeyhole size={17} />}
            Se connecter
          </button>
        </form>
        <p className="auth-bottom">Pas encore de compte ? <Link href="/organiser/inscription">Créer un compte organisateur</Link></p>
      </section>
    </main>
  );
}