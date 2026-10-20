import { redirect } from "next/navigation";

/** La raíz no tiene contenido propio: todo el panel vive bajo el grupo de
 * rutas `(panel)`, cuyo layout ya resuelve la sesión (ver
 * `app/(panel)/layout.tsx`) y redirige a `/login` si no hay una válida. */
export default function RootPage() {
  redirect("/services");
}
