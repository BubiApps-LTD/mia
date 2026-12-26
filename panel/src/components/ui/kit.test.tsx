// SPDX-License-Identifier: AGPL-3.0-only

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { CopyIcon, SearchIcon } from "lucide-react";
import { toast } from "sonner";
import { afterEach, describe, expect, it } from "vitest";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { Input } from "@/components/ui/input";
import {
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemGroup,
  ItemTitle,
} from "@/components/ui/item";
import { Kbd } from "@/components/ui/kbd";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Popover,
  PopoverContent,
  PopoverDescription,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Separator } from "@/components/ui/separator";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import { Skeleton } from "@/components/ui/skeleton";
import { Toaster } from "@/components/ui/sonner";
import { Spinner } from "@/components/ui/spinner";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { expectAccessible } from "@/test/axe";
import { contrast } from "@/test/contrast";
import { BUTTON_BASE_CLASS, BUTTON_VARIANT_CLASSES } from "@/theme/controls";

// Component kit (P13.02, ADR-0035, ui-stack §2 and §6). There is no /dev gallery route; each kit file
// has a render test here instead: it renders, behaves (open, toggle, select), and passes axe.

// vitest runs from panel/ (vite root)
const SRC = resolve(process.cwd(), "src");
const UI = join(SRC, "components/ui");
const KIT = readdirSync(UI)
  .filter((name) => name.endsWith(".tsx") && !name.endsWith(".test.tsx"))
  .map((name) => name.replace(/\.tsx$/, ""))
  .sort();

function source(name: string): string {
  return readFileSync(join(UI, `${name}.tsx`), "utf8");
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

// Every kit file whose component takes keyboard focus (a control, a trigger, a link-able item).
const FOCUSABLE = [
  "badge",
  "button",
  "checkbox",
  "dialog",
  "input",
  "input-group",
  "item",
  "native-select",
  "sheet",
  "sidebar",
  "switch",
  "tabs",
  "textarea",
];

// The shadcn v4 defaults the panel replaces: a 50 % alpha ring (2.00:1 on a light card), raw
// palette colours and next-themes (ui-stack §6).
const FORBIDDEN: [RegExp, string][] = [
  [/ring-\[3px\]/, "3 px alpha focus ring"],
  [/\bring-[a-z-]+\/\d+/, "focus ring with alpha"],
  [/\bbg-black\b|\btext-white\b/, "raw colour"],
  [/from "next-themes"/, "next-themes"],
  [/^"use client"/m, "use client directive"],
  [/dark:bg-input/, "dark input fill"],
];

afterEach(() => {
  delete document.documentElement.dataset["theme"];
});

const RENDER: Record<string, () => Promise<void>> = {
  "alert-dialog": async () => {
    render(
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button variant="destructive">Revoke token</Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke this token?</AlertDialogTitle>
            <AlertDialogDescription>Agents using it lose access at once.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction>Revoke</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Revoke token" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Revoke this token?" });
    expect(dialog).toHaveAccessibleDescription("Agents using it lose access at once.");
    expect(dialog.className).toContain("bg-popover");
    await expectAccessible();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
  },
  alert: async () => {
    render(
      <Alert variant="warning">
        <AlertTitle>Save this key</AlertTitle>
        <AlertDescription>It is shown only once.</AlertDescription>
      </Alert>,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Save this key");
    expect(alert.className).toContain("text-warning");
    await expectAccessible();
  },
  badge: async () => {
    render(
      <p>
        <Badge variant="success">Connected</Badge> <Badge variant="destructive">Sync failed</Badge>
      </p>,
    );
    expect(screen.getByText("Connected").className).toContain("bg-success-soft");
    // P24.67 (ADR-0057): a failure is a red wash with a red border, the same shape as 'Connected'
    const failed = screen.getByText("Sync failed").className;
    expect(failed).toContain("bg-destructive-soft");
    expect(failed).toContain("border-destructive/40");
    expect(failed).not.toContain("destructive-solid");
    await expectAccessible();
  },
  breadcrumb: async () => {
    render(
      <Breadcrumb>
        <BreadcrumbList>
          <BreadcrumbItem>
            <BreadcrumbLink href="/projects">Projects</BreadcrumbLink>
          </BreadcrumbItem>
          <BreadcrumbSeparator />
          <BreadcrumbItem>
            <BreadcrumbPage>Sources</BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>,
    );
    expect(screen.getByRole("navigation", { name: "breadcrumb" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Projects" })).toHaveAttribute("href", "/projects");
    expect(screen.getByText("Sources")).toHaveAttribute("aria-current", "page");
    await expectAccessible();
  },
  button: async () => {
    render(
      <div>
        <Button>Save</Button>
        <Button variant="secondary">Test</Button>
        <Button variant="link">Learn more</Button>
        <Button size="icon" aria-label="Copy">
          <CopyIcon aria-hidden="true" />
        </Button>
        <Button asChild variant="outline">
          <a href="/agents">Agents</a>
        </Button>
      </div>,
    );
    expect(screen.getByRole("button", { name: "Copy" })).toHaveAttribute("data-size", "icon");
    expect(screen.getByRole("link", { name: "Agents" }).className).toContain("border-2");
    expect(screen.getByRole("button", { name: "Save" }).className).toContain(
      "focus-visible:ring-2",
    );
    await expectAccessible();
  },
  card: async () => {
    render(
      <Card>
        <CardHeader>
          <CardTitle>RevenueCat</CardTitle>
          <CardDescription>Subscriptions and revenue events</CardDescription>
        </CardHeader>
        <CardContent>Connected</CardContent>
      </Card>,
    );
    expect(screen.getByText("RevenueCat").closest("[data-slot=card]")).toHaveClass("bg-card");
    await expectAccessible();
  },
  checkbox: async () => {
    render(
      <div className="flex items-center gap-2">
        <Checkbox id="saved" />
        <Label htmlFor="saved">I saved the master key</Label>
      </div>,
    );
    const box = screen.getByRole("checkbox", { name: "I saved the master key" });
    expect(box).toHaveAttribute("aria-checked", "false");
    expect(box.className).toContain("border-2 border-input");
    fireEvent.click(box);
    expect(box).toHaveAttribute("aria-checked", "true");
    await expectAccessible();
  },
  collapsible: async () => {
    render(
      <Collapsible>
        <CollapsibleTrigger>How to get the key</CollapsibleTrigger>
        <CollapsibleContent>Open the vendor settings.</CollapsibleContent>
      </Collapsible>,
    );
    const trigger = screen.getByRole("button", { name: "How to get the key" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Open the vendor settings.")).toBeVisible();
    await expectAccessible();
  },
  dialog: async () => {
    render(
      <Dialog>
        <DialogTrigger asChild>
          <Button>Connect RevenueCat</Button>
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Connect RevenueCat</DialogTitle>
            <DialogDescription>Paste a secret API key.</DialogDescription>
          </DialogHeader>
        </DialogContent>
      </Dialog>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Connect RevenueCat" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect RevenueCat" });
    expect(document.querySelector("[data-slot=dialog-overlay]")).toHaveClass("bg-overlay");
    await expectAccessible();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  },
  "dropdown-menu": async () => {
    render(
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost">Account</Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuLabel>Signed in</DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem>Settings</DropdownMenuItem>
          <DropdownMenuItem variant="destructive">Sign out</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>,
    );
    fireEvent.keyDown(screen.getByRole("button", { name: "Account" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((i) => i.textContent),
    ).toEqual(["Settings", "Sign out"]);
    await expectAccessible();
  },
  empty: async () => {
    render(
      <Empty>
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <SearchIcon aria-hidden="true" />
          </EmptyMedia>
          <EmptyTitle>No source yet</EmptyTitle>
          <EmptyDescription>Connect one to start pulling data.</EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button>Add a source</Button>
        </EmptyContent>
      </Empty>,
    );
    expect(screen.getByText("No source yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add a source" })).toBeInTheDocument();
    await expectAccessible();
  },
  field: async () => {
    render(
      <FieldSet>
        <FieldLegend>Credential</FieldLegend>
        <FieldGroup>
          <Field data-invalid="true">
            <FieldLabel htmlFor="key">Secret API key</FieldLabel>
            <Input id="key" aria-invalid="true" aria-describedby="key-hint" />
            <FieldDescription id="key-hint">Starts with sk_.</FieldDescription>
            <FieldError errors={[{ message: "Enter the key." }, { message: "Enter the key." }]} />
          </Field>
        </FieldGroup>
      </FieldSet>,
    );
    expect(screen.getByRole("group", { name: "Credential" })).toBeInTheDocument();
    expect(screen.getByLabelText("Secret API key")).toHaveAccessibleDescription("Starts with sk_.");
    // duplicate messages collapse to one line
    expect(screen.getByRole("alert")).toHaveTextContent(/^Enter the key\.$/);
    await expectAccessible();
  },
  input: async () => {
    render(<Input aria-label="Project name" placeholder="Simple Kashbok" />);
    const input = screen.getByRole("textbox", { name: "Project name" });
    expect(input).toHaveAttribute("data-slot", "input");
    fireEvent.change(input, { target: { value: "Kashbok" } });
    expect(input).toHaveValue("Kashbok");
    await expectAccessible();
  },
  "input-group": async () => {
    render(
      <InputGroup>
        <InputGroupInput aria-label="Endpoint" readOnly value="https://mia.example/mcp" />
        <InputGroupAddon align="inline-end">
          <InputGroupButton aria-label="Copy endpoint" size="icon-xs">
            <CopyIcon aria-hidden="true" />
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>,
    );
    const input = screen.getByRole("textbox", { name: "Endpoint" });
    // the group draws the boundary and the focus ring; the inner control draws neither
    expect(input.closest("[data-slot=input-group]")?.className).toContain("border-2 border-input");
    expect(input.className).toContain("border-0");
    expect(screen.getByRole("button", { name: "Copy endpoint" })).toHaveAttribute("type", "button");
    await expectAccessible();
  },
  item: async () => {
    render(
      <ItemGroup>
        <Item role="listitem" variant="outline">
          <ItemContent>
            <ItemTitle>Simple Kashbok</ItemTitle>
            <ItemDescription>iOS · com.example.kashbok</ItemDescription>
          </ItemContent>
          <ItemActions>
            <Button size="sm" variant="outline">
              Edit
            </Button>
          </ItemActions>
        </Item>
      </ItemGroup>,
    );
    expect(within(screen.getByRole("list")).getAllByRole("listitem")).toHaveLength(1);
    await expectAccessible();
  },
  kbd: async () => {
    render(
      <p>
        Press <Kbd>/</Kbd> to search
      </p>,
    );
    expect(screen.getByText("/").tagName).toBe("KBD");
    await expectAccessible();
  },
  label: async () => {
    render(
      <div>
        <Label htmlFor="alias">Alias</Label>
        <Input id="alias" />
      </div>,
    );
    expect(screen.getByLabelText("Alias")).toHaveAttribute("id", "alias");
    await expectAccessible();
  },
  "native-select": async () => {
    render(
      <div>
        <Label htmlFor="platform">Platform</Label>
        <NativeSelect id="platform" defaultValue="ios">
          <NativeSelectOption value="ios">iOS</NativeSelectOption>
          <NativeSelectOption value="android">Android</NativeSelectOption>
        </NativeSelect>
      </div>,
    );
    const select = screen.getByRole("combobox", { name: "Platform" });
    expect(select.className).toContain("border-2 border-input");
    fireEvent.change(select, { target: { value: "android" } });
    expect(select).toHaveValue("android");
    await expectAccessible();
  },
  popover: async () => {
    render(
      <Popover>
        <PopoverTrigger asChild>
          <Button variant="ghost">What is this?</Button>
        </PopoverTrigger>
        <PopoverContent aria-label="Master key help">
          <PopoverTitle>Master key</PopoverTitle>
          <PopoverDescription>It decrypts every saved credential.</PopoverDescription>
        </PopoverContent>
      </Popover>,
    );
    fireEvent.click(screen.getByRole("button", { name: "What is this?" }));
    const content = await screen.findByRole("dialog", { name: "Master key help" });
    expect(content).toHaveTextContent("It decrypts every saved credential.");
    await expectAccessible();
  },
  separator: async () => {
    render(
      <div>
        <p>Above</p>
        <Separator decorative={false} />
        <p>Below</p>
      </div>,
    );
    expect(screen.getByRole("separator")).toHaveClass("bg-border");
    await expectAccessible();
  },
  sheet: async () => {
    render(
      <Sheet open>
        <SheetContent side="left">
          <SheetHeader>
            <SheetTitle>Navigation</SheetTitle>
            <SheetDescription>Pages of this panel.</SheetDescription>
          </SheetHeader>
        </SheetContent>
      </Sheet>,
    );
    const sheet = await screen.findByRole("dialog", { name: "Navigation" });
    expect(sheet.className).toContain("bg-popover");
    expect(within(sheet).getByRole("button", { name: "Close" })).toBeInTheDocument();
    await expectAccessible();
  },
  sidebar: async () => {
    render(
      <SidebarProvider>
        <Sidebar>
          <SidebarHeader>MIA</SidebarHeader>
          <SidebarContent>
            <SidebarGroup>
              <SidebarGroupLabel>Work</SidebarGroupLabel>
              <SidebarMenu>
                <SidebarMenuItem>
                  <SidebarMenuButton asChild isActive>
                    <a href="/projects">Projects</a>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              </SidebarMenu>
            </SidebarGroup>
          </SidebarContent>
        </Sidebar>
        <SidebarInset>
          <SidebarTrigger />
          <h1>Projects</h1>
        </SidebarInset>
      </SidebarProvider>,
    );
    const link = screen.getByRole("link", { name: "Projects" });
    expect(link).toHaveAttribute("data-active", "true");
    const sidebar = document.querySelector("[data-slot=sidebar][data-state]");
    expect(sidebar).toHaveAttribute("data-state", "expanded");
    fireEvent.click(screen.getByRole("button", { name: "Toggle sidebar" }));
    expect(sidebar).toHaveAttribute("data-state", "collapsed");
    // the keyboard shortcut toggles it back
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(sidebar).toHaveAttribute("data-state", "expanded");
    // no cookie: the shell owns persistence (shadcn writes `sidebar_state`)
    expect(document.cookie).not.toContain("sidebar_state");
    await expectAccessible();
  },
  skeleton: async () => {
    render(<Skeleton data-testid="row" className="h-4 w-40" />);
    expect(screen.getByTestId("row")).toHaveClass("animate-pulse", "bg-accent");
    await expectAccessible();
  },
  sonner: async () => {
    document.documentElement.dataset["theme"] = "dark";
    render(<Toaster />);
    act(() => {
      toast.success("Connection saved");
    });
    expect(await screen.findByText("Connection saved")).toBeInTheDocument();
    const toaster = () => document.querySelector("[data-sonner-toaster]");
    expect(toaster()).toHaveAttribute("data-sonner-theme", "dark");
    // follows the panel's own theme switch (no next-themes)
    act(() => {
      document.documentElement.dataset["theme"] = "light";
    });
    await waitFor(() => {
      expect(toaster()).toHaveAttribute("data-sonner-theme", "light");
    });
    await expectAccessible();
  },
  spinner: async () => {
    render(
      <Button disabled>
        <Spinner /> Testing
      </Button>,
    );
    expect(screen.getByRole("status", { name: "Loading" })).toHaveClass("animate-spin");
    await expectAccessible();
  },
  switch: async () => {
    render(
      <div className="flex items-center gap-2">
        <Switch id="stream" />
        <Label htmlFor="stream">Pull this stream</Label>
      </div>,
    );
    const toggle = screen.getByRole("switch", { name: "Pull this stream" });
    // the 2 px token boundary of ADR-0035 (P13.01 left the switch to this task)
    expect(toggle.className).toContain("border-2 border-input");
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    await expectAccessible();
  },
  table: async () => {
    render(
      <Table>
        <TableCaption>Recent calls</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead>Tool</TableHead>
            <TableHead>Time</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell>sql_query</TableCell>
            <TableCell>2 min ago</TableCell>
          </TableRow>
        </TableBody>
      </Table>,
    );
    const table = screen.getByRole("table", { name: "Recent calls" });
    expect(within(table).getAllByRole("columnheader")).toHaveLength(2);
    await expectAccessible();
  },
  tabs: async () => {
    render(
      <Tabs defaultValue="apps">
        <TabsList aria-label="Project">
          <TabsTrigger value="apps">Apps</TabsTrigger>
          <TabsTrigger value="sources">Sources</TabsTrigger>
        </TabsList>
        <TabsContent value="apps">App list</TabsContent>
        <TabsContent value="sources">Source list</TabsContent>
      </Tabs>,
    );
    const sources = screen.getByRole("tab", { name: "Sources" });
    expect(sources).toHaveAttribute("aria-selected", "false");
    fireEvent.mouseDown(sources, { button: 0 });
    expect(sources).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Source list");
    // P24.70: a pointer press marks the trigger so the focus ring stays off; a key press clears the mark
    fireEvent.pointerDown(sources, { button: 0 });
    expect(sources).toHaveAttribute("data-pointer-focus");
    expect(sources.className).toContain("not-data-[pointer-focus]:focus-visible:ring-2");
    fireEvent.keyDown(sources, { key: "ArrowLeft" });
    expect(sources).not.toHaveAttribute("data-pointer-focus");
    fireEvent.pointerDown(sources, { button: 0 });
    fireEvent.blur(sources);
    expect(sources).not.toHaveAttribute("data-pointer-focus");
    await expectAccessible();
  },
  textarea: async () => {
    render(<Textarea aria-label="Notes" />);
    const area = screen.getByRole("textbox", { name: "Notes" });
    expect(area.className).toContain("border-2 border-input");
    await expectAccessible();
  },
  tooltip: async () => {
    render(
      <TooltipProvider>
        <Tooltip open>
          <TooltipTrigger asChild>
            <Button size="icon" aria-label="Copy token">
              <CopyIcon aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Copy token</TooltipContent>
        </Tooltip>
      </TooltipProvider>,
    );
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Copy token");
    await expectAccessible();
  },
};

describe("component kit", () => {
  it("has a render test for every kit file and no extra entries", () => {
    expect(Object.keys(RENDER).sort()).toEqual(KIT);
    // the ui-stack §2 "now" set (button and input replaced, select and command deferred)
    expect(KIT.length).toBe(30);
  });

  for (const name of Object.keys(RENDER).sort()) {
    it(`renders ${name}`, async () => {
      await (RENDER[name] as () => Promise<void>)();
    });
  }
});

describe("component kit gates", () => {
  it("every kit file carries the SPDX header and the shadcn origin", () => {
    const missing = KIT.filter((name) => {
      const text = source(name);
      return (
        !text.startsWith("// SPDX-License-Identifier: AGPL-3.0-only\n") ||
        !text.includes("Derived from shadcn/ui new-york-v4 (MIT, see panel/NOTICE)")
      );
    });
    expect(missing).toEqual([]);
    const notice = readFileSync(resolve(process.cwd(), "NOTICE"), "utf8");
    expect(notice).toContain("MIT License");
    expect(notice).toContain("Copyright (c) 2023 shadcn");
  });

  it("keeps the shadcn defaults the panel gates reject out of the kit", () => {
    const offenders = KIT.flatMap((name) =>
      FORBIDDEN.flatMap(([pattern, why]) =>
        pattern.test(source(name)) ? [`${name}: ${why}`] : [],
      ),
    );
    expect(offenders).toEqual([]);
  });

  it("gives every focusable kit component the solid 2 px focus ring", () => {
    expect(FOCUSABLE.every((name) => KIT.includes(name))).toBe(true);
    const shared =
      /\b(FOCUS_RING_CLASS|INPUT_CLASS|SELECT_CLASS|TEXTAREA_CLASS|SWITCH_CLASS|BUTTON_BASE_CLASS)\b/;
    const missing = FOCUSABLE.filter((name) => {
      const text = source(name);
      return !(text.includes("focus-visible:ring-2") || shared.test(text));
    });
    expect(missing).toEqual([]);
  });

  it("imports lucide icons by name only and never from a CDN", () => {
    const files = sourceFiles(SRC);
    const lucide = files.filter((file) => readFileSync(file, "utf8").includes("lucide-react"));
    expect(lucide.length).toBeGreaterThan(5);
    const bad = files.flatMap((file) => {
      const text = readFileSync(file, "utf8");
      return [
        /import \* as \w+ from "lucide-react"/,
        /import \w+(,|\s+from) [^;]*"lucide-react"/,
        /lucide-react\/dynamic|DynamicIcon|lucide-static|unpkg|jsdelivr/,
      ].some((pattern) => pattern.test(text))
        ? [file]
        : [];
    });
    expect(bad).toEqual([]);
  });

  it("adds no /dev gallery route (production stays clean)", () => {
    const routes = readFileSync(join(SRC, "router.tsx"), "utf8");
    expect(routes).not.toMatch(/["'`]\/dev\b|gallery|storybook/i);
    expect(sourceFiles(SRC).filter((file) => /gallery|stories/i.test(file))).toEqual([]);
  });

  it("keeps one Slot (radix-ui umbrella) and no next-themes dependency", () => {
    const pkg = JSON.parse(readFileSync(resolve(process.cwd(), "package.json"), "utf8")) as {
      dependencies: Record<string, string>;
      devDependencies: Record<string, string>;
    };
    const deps = { ...pkg.dependencies, ...pkg.devDependencies };
    expect(Object.keys(deps).filter((d) => d.startsWith("@radix-ui/"))).toEqual([]);
    expect(deps).not.toHaveProperty("next-themes");
    for (const dep of ["radix-ui", "sonner", "lucide-react", "tw-animate-css"]) {
      expect(deps, dep).toHaveProperty(dep);
    }
  });

  it("drops every transform under prefers-reduced-motion (P13.13: 100 ms opacity only)", () => {
    const css = readFileSync(join(SRC, "index.css"), "utf8");
    expect(css).toContain('@import "tw-animate-css";');
    expect(css).toMatch(
      /@media \(prefers-reduced-motion: reduce\) \{[^}]*\{[^}]*--tw-enter-scale: 1 !important;[^}]*--tw-animation-duration: 100ms !important;[^}]*transition-duration: 100ms !important;/,
    );
  });
});

/** The custom properties of the token block whose selector list is exactly `selector` (index.css). */
function themeTokens(selector: string): Record<string, string> {
  const css = readFileSync(join(SRC, "index.css"), "utf8");
  const start = css.indexOf(`${selector} {`);
  expect(start, selector).toBeGreaterThanOrEqual(0);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries(
    [...body.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1] as string, m[2] as string]),
  );
}

describe("disabled primary button (P24.01, J-13)", () => {
  it("has its own disabled token pair, distinct from enabled and lower in contrast, in both themes", () => {
    const themes = {
      light: themeTokens(':root,\n:root[data-theme="light"]'),
      dark: themeTokens(':root[data-theme="dark"]'),
    };
    for (const [name, set] of Object.entries(themes)) {
      const fill = set["primary-disabled"];
      const text = set["primary-disabled-foreground"];
      expect(fill, `${name} --primary-disabled`).toBeDefined();
      expect(text, `${name} --primary-disabled-foreground`).toBeDefined();
      expect(fill, name).not.toBe(set["primary"]);
      const enabled = contrast(set["primary-foreground"] as string, set["primary"] as string);
      const disabled = contrast(text as string, fill as string);
      // reads as disabled: clearly lower than the enabled pair, still legible as a label
      expect(disabled, name).toBeLessThan(enabled - 2);
      expect(disabled, name).toBeGreaterThanOrEqual(2);
      // the fill sits apart from the page so the button keeps its shape
      expect(fill, name).not.toBe(set["background"]);
    }
  });

  it("draws the disabled pair without hover or press, with the not-allowed cursor", () => {
    const base = BUTTON_BASE_CLASS.split(" ");
    const primary = BUTTON_VARIANT_CLASSES.default.split(" ");
    expect(base).toContain("disabled:cursor-not-allowed");
    expect(base).not.toContain("disabled:pointer-events-none");
    expect(primary).toEqual(
      expect.arrayContaining([
        "disabled:bg-primary-disabled",
        "disabled:text-primary-disabled-foreground",
        "disabled:opacity-100",
      ]),
    );
    // hover and press only while enabled
    expect(primary.filter((c) => /^(hover:|active:|motion-safe:)/.test(c))).toEqual([]);
    expect(primary).toContain("not-disabled:hover:bg-primary/90");
  });

  it("is aria-disabled and ignores click and Enter", () => {
    let clicks = 0;
    render(
      <Button
        disabled
        onClick={() => {
          clicks += 1;
        }}
      >
        Apply
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Apply" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(button);
    fireEvent.keyDown(button, { key: "Enter" });
    fireEvent.keyUp(button, { key: "Enter" });
    expect(clicks).toBe(0);
    cleanup();
    render(<Button>Apply</Button>);
    expect(screen.getByRole("button", { name: "Apply" })).not.toHaveAttribute("aria-disabled");
  });
});
