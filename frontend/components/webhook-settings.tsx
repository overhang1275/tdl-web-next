"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button, Card, Input } from "@/components/ui";
import { apiFetch } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";

export interface WebhookData {
  url: string;
  secret_set: boolean;
}

interface WebhookPayload {
  url: string;
  secret?: string;
  clear_secret: boolean;
}

export function WebhookSettings({ data }: { data: WebhookData }) {
  const queryClient = useQueryClient();
  const [clearSecret, setClearSecret] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const save = useMutation({
    mutationFn: (payload: WebhookPayload) =>
      apiFetch<unknown>("/api/v1/settings/webhook", {
        method: "PUT",
        body: JSON.stringify(payload),
      }),
    onSuccess: () => {
      setClearSecret(false);
      setFormKey((key) => key + 1);
      queryClient.invalidateQueries({ queryKey: queryKeys.settings });
      toast.success("Webhook guardado");
    },
    onError: (error) => toast.error(error.message),
  });
  const test = useMutation({
    mutationFn: () =>
      apiFetch<{ status: string }>("/api/v1/settings/webhook/test", { method: "POST" }),
    onSuccess: () => toast.success("Webhook enviado"),
    onError: (error) => toast.error(error.message),
  });
  const error = save.error ?? test.error;

  return (
    <Card className="mt-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-semibold">Notificaciones</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            POST JSON cuando un job termina o falla. Firma HMAC-SHA256 opcional.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            save.reset();
            test.mutate();
          }}
          disabled={!data.url || save.isPending || test.isPending}
        >
          <Send className="h-4 w-4" />
          {test.isPending ? "Enviando…" : "Probar"}
        </Button>
      </div>
      <form
        key={`${formKey}-${data.url}-${data.secret_set}`}
        autoComplete="off"
        className="mt-4 space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const url = String(form.get("url") ?? "").trim();
          const secret = String(form.get("secret") ?? "").trim();
          test.reset();
          save.mutate({ url, ...(secret ? { secret } : {}), clear_secret: clearSecret });
        }}
      >
        <div>
          <label htmlFor="settings-webhook-url" className="text-sm font-medium">
            URL del webhook
          </label>
          <Input
            id="settings-webhook-url"
            name="url"
            type="url"
            className="mt-1 font-mono"
            maxLength={2048}
            spellCheck={false}
            defaultValue={data.url}
            placeholder="https://ejemplo.test/tdl"
            aria-describedby="webhook-url-help"
          />
          <p id="webhook-url-help" className="mt-1 text-xs text-muted-foreground">
            Solo http:// o https://. Déjala vacía para desactivar las notificaciones.
          </p>
        </div>
        <div>
          <label htmlFor="settings-webhook-secret" className="text-sm font-medium">
            Secreto HMAC
          </label>
          <Input
            id="settings-webhook-secret"
            name="secret"
            type="password"
            className="mt-1"
            maxLength={256}
            autoComplete="new-password"
            disabled={clearSecret}
            placeholder={data.secret_set ? "Dejar vacío para conservar" : "Opcional"}
            aria-describedby="webhook-secret-help"
          />
          <p id="webhook-secret-help" className="mt-1 text-xs text-muted-foreground">
            Si lo configuras, cada envío incluye X-TDL-Signature.
          </p>
          {data.secret_set && (
            <label className="mt-2 flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={clearSecret}
                onChange={(event) => setClearSecret(event.target.checked)}
              />
              Quitar secreto
            </label>
          )}
        </div>
        <Button type="submit" disabled={save.isPending || test.isPending}>
          {save.isPending ? "Guardando…" : "Guardar webhook"}
        </Button>
      </form>
      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error.message}
        </p>
      )}
    </Card>
  );
}
