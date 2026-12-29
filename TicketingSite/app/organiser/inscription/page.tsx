"use client";

import Link from "next/link";
import { useState } from "react";
import type { FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, LoaderCircle, Ticket, UserPlus } from "lucide-react";
import { createClient } from "@/lib/supabase";

export default function OrganiserSignupPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");
    if (password !== confirmation) {
      setError("Les deux mots de passe ne correspondent pas.");
      return;
    }
    setLoading(true);
    try {
      const supabase = createClient();
      const { data, error: authError } = await supabase.auth.signUp({
        email: email.trim(),
        password,
        options: {
          emailRedirectTo: window.location.origin + "/organiser/connexion"
        }
      });
      if (authError) throw authError;
      if (data.session) {
        router.replace("/organiser");
      } else {
        setNotice("Votre compte a été créé. Consultez votre boîte e-mail pour confirmer votre adresse, puis connectez-vous.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Création du compte impossible.");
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
        <span className="auth-icon"><UserPlus size={22} /></span>
        <p className="eyebrow">Espace organisateur</p>
        <h1>Créez votre espace.</h1>
        <p className="auth-description">Un compte suffit pour commencer à publier et gérer vos événements.</p>
        {error && <div className="feedback error" role="alert">{error}</div>}
        {notice && <div className="feedback success" role="status">{notice}</div>}
        <form onSubmit={submit} className="auth-form">
          <label htmlFor="signup-email">Adresse e-mail</label>
          <input id="signup-email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="vous@exemple.com" />
          <label htmlFor="signup-password">Mot de passe</label>
          <input id="signup-password" type="password" autoComplete="new-password" required minLength={8} value={password} onChange={(event) => setPassword(event.target.value)} placeholder="8 caractères minimum" />
          <label htmlFor="signup-confirm">Confirmer le mot de passe</label>
          <input id="signup-confirm" type="password" autoComplete="new-password" required minLength={8} value={confirmation} onChange={(event) => setConfirmation(event.target.value)} placeholder="Répétez le mot de passe" />
          <button className="button button-dark full-button" type="submit" disabled={loading}>
            {loading ? <LoaderCircle className="spin" size={17} /> : <UserPlus size={17} />}
            Créer mon compte
          </button>
        </form>
        <p className="auth-bottom">Vous avez déjà un compte ? <Link href="/organiser/connexion">Se connecter</Link></p>
      </section>
    </main>
  );
}