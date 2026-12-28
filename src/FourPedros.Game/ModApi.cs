using System;
using System.Threading;
using HarmonyLib;
using UnityEngine;

namespace FourPedros
{
    // Known-good baseline: verified on Linux and macOS on V3.5.0 (b16).
    public sealed class ModApi : IModApi
    {
        private const string HarmonyId = "fourpedros.smoketest";
        private static int patchExecuted;

        public void InitMod(Mod _modInstance)
        {
            Debug.Log("[4Pedros] Version 0.1.3 initialized.");
            Debug.Log("[4Pedros] Harmony assembly: " + typeof(Harmony).Assembly.FullName);

            BloodMoonSpawnPatch.Install();

            try
            {
                var original = AccessTools.DeclaredMethod(typeof(GameManager), "Update", Type.EmptyTypes);
                if (original == null)
                {
                    Debug.LogError("[4Pedros] GameManager.Update() not found.");
                    return;
                }

                var postfix = AccessTools.DeclaredMethod(typeof(ModApi), nameof(AfterUpdate));
                new Harmony(HarmonyId).Patch(original, postfix: new HarmonyMethod(postfix));
                Debug.Log("[4Pedros] Harmony patch installed successfully.");
            }
            catch (Exception ex)
            {
                Debug.LogError($"[4Pedros] Harmony patch failed: {ex}");
            }

            try
            {
                DamageTrace.Install();
            }
            catch (Exception ex)
            {
                Debug.LogError($"[4Pedros] Damage Trace initialization failed: {ex}");
            }
        }

        private static void AfterUpdate()
        {
            if (Volatile.Read(ref patchExecuted) != 0 ||
                Interlocked.Exchange(ref patchExecuted, 1) != 0)
                return;

            Debug.Log("[4Pedros] Harmony postfix executed successfully.");
        }
    }
}
