// Security-rule tests. Run with:  cd firebase && npm install && npm test   (needs Java)
import { test, before, after, beforeEach } from "node:test";
import { readFileSync } from "node:fs";
import { initializeTestEnvironment, assertFails, assertSucceeds } from "@firebase/rules-unit-testing";
import { doc, getDoc, setDoc, updateDoc, deleteDoc, collection, getDocs } from "firebase/firestore";

let env;
before(async () => {
  env = await initializeTestEnvironment({
    projectId: "demo-idi",
    firestore: { rules: readFileSync("firestore.rules", "utf8"), host: "127.0.0.1", port: 8080 },
  });
});
after(async () => env.cleanup());
beforeEach(async () => {
  await env.clearFirestore();
  await env.withSecurityRulesDisabled(async (ctx) => {
    const db = ctx.firestore();
    await setDoc(doc(db, "admins/admin1"), { email: "admin@x.org" });
    await setDoc(doc(db, "users/alice"), { email: "alice@x.org", status: "approved" });
    await setDoc(doc(db, "apiKeys/alice"), { key: "AIza-alice" });
    await setDoc(doc(db, "users/bob"), { email: "bob@x.org", status: "requested" });
    await setDoc(doc(db, "apiKeys/bob"), { key: "AIza-bob-preassigned" });
  });
});
const as = (uid, email) => env.authenticatedContext(uid, { email }).firestore();

test("a person reads only their own key, and only while approved", async () => {
  await assertSucceeds(getDoc(doc(as("alice", "alice@x.org"), "apiKeys/alice")));
  await assertFails(getDoc(doc(as("alice", "alice@x.org"), "apiKeys/bob")));
  await assertFails(getDoc(doc(as("bob", "bob@x.org"), "apiKeys/bob")));       // not approved yet
  await assertFails(getDocs(collection(as("alice", "alice@x.org"), "apiKeys")));
  await assertFails(getDoc(doc(env.unauthenticatedContext().firestore(), "apiKeys/alice")));
});

test("nobody can approve themselves", async () => {
  const carol = as("carol", "carol@x.org");
  await assertFails(setDoc(doc(carol, "users/carol"), { email: "carol@x.org", status: "approved" }));
  await assertSucceeds(setDoc(doc(carol, "users/carol"), { email: "carol@x.org", status: "new" }));
  await assertSucceeds(updateDoc(doc(carol, "users/carol"), { status: "requested", name: "Carol" }));
  await assertFails(updateDoc(doc(carol, "users/carol"), { status: "approved" }));
  await assertFails(updateDoc(doc(as("bob", "bob@x.org"), "users/bob"), { status: "approved" }));
  await assertFails(setDoc(doc(carol, "apiKeys/carol"), { key: "mine" }));
});

test("profiles: own email only, no other people's profiles", async () => {
  await assertFails(setDoc(doc(as("dan", "dan@x.org"), "users/dan"), { email: "someone@x.org", status: "new" }));
  await assertFails(getDoc(doc(as("alice", "alice@x.org"), "users/bob")));
  await assertFails(getDocs(collection(as("alice", "alice@x.org"), "users")));
  await assertSucceeds(updateDoc(doc(as("alice", "alice@x.org"), "users/alice"), { device_id: "pc-1", last_seen: "now" }));
});

test("admins manage everything", async () => {
  const a = as("admin1", "admin@x.org");
  await assertSucceeds(getDocs(collection(a, "users")));
  await assertSucceeds(setDoc(doc(a, "apiKeys/bob"), { key: "AIza-new" }));
  await assertSucceeds(updateDoc(doc(a, "users/bob"), { status: "approved" }));
  await assertSucceeds(deleteDoc(doc(a, "apiKeys/alice")));
  await assertFails(setDoc(doc(as("alice", "alice@x.org"), "admins/alice"), { email: "alice@x.org" }));
});

test("a revoked person loses access immediately", async () => {
  await env.withSecurityRulesDisabled(async (ctx) => updateDoc(doc(ctx.firestore(), "users/alice"), { status: "revoked" }));
  await assertFails(getDoc(doc(as("alice", "alice@x.org"), "apiKeys/alice")));
  await assertFails(updateDoc(doc(as("alice", "alice@x.org"), "users/alice"), { status: "requested" }));
});
