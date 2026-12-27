"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { apiService } from "@/services/api";
import { FormAlert } from "@/components/auth/FormAlert";
import { URLs } from "@/lib/urls";
import { isThemePreference } from "@/lib/theme";
import { useThemeProfileSync } from "@/providers/ThemeProfileContext";

type PreferencesFormData = {
  timezone: string;
  notification_preferences: string;
};

function timezoneExample(timezone: string): string {
  try {
    const localTime = new Intl.DateTimeFormat("en-GB", {
      timeZone: timezone,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date("2026-01-01T12:00:00Z"));
    return `Example: 12:00 UTC on 1 Jan 2026 is ${localTime} in ${timezone}.`;
  } catch {
    return "Time example unavailable for this timezone.";
  }
}

export default function PreferencesPage() {
  const theme = useThemeProfileSync();
  const [loading, setLoading] = useState(false);
  const [profileWritable, setProfileWritable] = useState<boolean | undefined>(undefined);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);
  
  const [formData, setFormData] = useState<PreferencesFormData>({
    timezone: "UTC",
    notification_preferences: "all",
  });

  useEffect(() => {
    let cancelled = false;

    async function loadPreferences() {
      try {
        const profile = await apiService.getProfile();
        if (cancelled) return;
        setProfileWritable(profile.preferences_writable);
        setFormData({
          timezone: profile.timezone || "UTC",
          notification_preferences: profile.notification_preferences || "all",
        });
      } catch (err) {
        if (!cancelled) setError("Could not load general profile preferences.");
        console.error("Failed to load preferences:", err);
      }
    }
    void loadPreferences();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const { name, value } = e.target;
    if (name === "theme_preference") {
      if (!isThemePreference(value)) {
        return;
      }

      void theme.selectTheme(value);
      return;
    }

    setFormData(prev => ({ ...prev, [name]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (profileWritable !== true) return;
    setLoading(true);
    setError(null);
    setSuccess(false);

    try {
      await apiService.updateProfile({
        timezone: formData.timezone,
        notification_preferences: formData.notification_preferences,
      });
      setSuccess(true);
    } catch (err) {
      const errorMsg = err instanceof Error ? err.message : "Failed to update preferences";
      setError(errorMsg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-medium">Preferences</h3>
        <p className="text-sm text-muted-foreground">
          Update your application settings.
        </p>
      </div>
      <Separator />
      
      {success && (
        <FormAlert
          type="success"
          title="Preferences Updated"
          message="Your preferences have been successfully updated."
          onDismiss={() => setSuccess(false)}
        />
      )}
      
      {error && (
        <FormAlert
          type="error"
          title="Update Failed"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}

      <form onSubmit={handleSubmit} className="w-full max-w-2xl space-y-6">
        <div className="space-y-2">
          <Label htmlFor="theme_preference">Theme</Label>
          <select
            id="theme_preference"
            name="theme_preference"
            aria-describedby="theme-help"
            value={theme.preference}
            disabled={theme.saving}
            onChange={handleChange}
            className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <option value="light">Light</option>
            <option value="dark">Dark</option>
            <option value="system">System</option>
          </select>
          <p id="theme-help" className="text-xs text-muted-foreground">
            {theme.saving
              ? "Saving theme to your account…"
              : theme.writable === true
              ? "Theme changes are saved immediately to your account and synced on other devices."
              : "Theme changes are saved on this browser. Account sync is not currently confirmed."}
          </p>
          {theme.error && <p role="alert" className="text-xs text-rose-600 dark:text-rose-300">{theme.error}</p>}
          <button type="button" disabled={theme.saving} onClick={() => void theme.selectTheme(theme.preference)} hidden={!theme.error} className="text-sm text-primary underline">Retry theme sync</button>
        </div>

        <div className="space-y-2">
          <Label htmlFor="timezone">Timezone</Label>
          <select
            id="timezone"
            name="timezone"
            disabled={profileWritable !== true}
            aria-describedby="timezone-help"
            value={formData.timezone}
            onChange={handleChange}
            className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <option value="UTC">UTC</option>
            <option value="America/New_York">Eastern Time (US & Canada)</option>
            <option value="America/Chicago">Central Time (US & Canada)</option>
            <option value="America/Denver">Mountain Time (US & Canada)</option>
            <option value="America/Los_Angeles">Pacific Time (US & Canada)</option>
            <option value="Europe/London">London</option>
            <option value="Europe/Paris">Paris</option>
            <option value="Asia/Tokyo">Tokyo</option>
            <option value="Asia/Calcutta">India Standard Time</option>
          </select>
          <p id="timezone-help" className="text-xs text-muted-foreground">
            {timezoneExample(formData.timezone)}
          </p>
        </div>

        <div className="space-y-2">
          <Label htmlFor="notification_preferences">Notifications</Label>
          <select
            id="notification_preferences"
            name="notification_preferences"
            disabled={profileWritable !== true}
            aria-describedby="notifications-help"
            value={formData.notification_preferences}
            onChange={handleChange}
            className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <option value="all">All notifications</option>
            <option value="important">Important only</option>
            <option value="none">None</option>
          </select>
          <p id="notifications-help" className="text-xs text-muted-foreground">
            Email categories are managed separately. Open{" "}
            <Link
              href={`${URLs.routes.console.mails()}#mail-preferences-heading`}
              className="rounded-sm text-primary underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            >
              Email categories
            </Link>{" "}
            to choose individual email types.
          </p>
        </div>

        <div className="flex items-center border-t border-border pt-4">
          <Button type="submit" disabled={loading || profileWritable !== true} className="bg-indigo-600 hover:bg-indigo-700 text-white">
            {loading ? "Saving..." : "Update preferences"}
          </Button>
        </div>
      </form>
    </div>
  );
}
