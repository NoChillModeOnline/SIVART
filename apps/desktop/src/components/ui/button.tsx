import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-md border text-xs font-medium transition-all duration-150 active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-scanner disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        default:
          "border-line bg-pane text-zinc-100 shadow-[0_2px_0_0_rgb(0_0_0/0.45),inset_0_1px_0_rgb(255_255_255/0.08)] hover:border-zinc-500 hover:bg-zinc-800 active:translate-y-px active:shadow-[0_1px_0_0_rgb(0_0_0/0.45)]",
        primary:
          "border-auditor/60 bg-gradient-to-b from-auditor/25 to-auditor/10 text-auditor shadow-[0_2px_0_0_rgb(0_0_0/0.45),inset_0_1px_0_rgb(255_255_255/0.14)] hover:border-auditor hover:shadow-[0_2px_0_0_rgb(0_0_0/0.45),0_0_18px_-4px_var(--c-auditor)] active:translate-y-px active:shadow-[0_1px_0_0_rgb(0_0_0/0.45)]",
        danger:
          "border-fault/70 bg-gradient-to-b from-fault/25 to-fault/10 text-fault shadow-[0_2px_0_0_rgb(0_0_0/0.45),inset_0_1px_0_rgb(255_255_255/0.14)] hover:border-fault hover:shadow-[0_2px_0_0_rgb(0_0_0/0.45),0_0_18px_-4px_var(--c-fault)] active:translate-y-px active:shadow-[0_1px_0_0_rgb(0_0_0/0.45)]",
        ghost: "border-transparent text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100",
      },
      size: { sm: "h-7 px-2", md: "h-8 px-3" },
    },
    defaultVariants: { variant: "default", size: "md" },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export function Button({ className, variant, size, asChild = false, ...props }: ButtonProps) {
  const Comp = asChild ? Slot : "button";
  return <Comp className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}
